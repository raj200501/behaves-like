"""Test-input generation and structure-aware mutation."""

from __future__ import annotations

import json
import random

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from behaves_like.generate import (
    MAX_CONTENT,
    content_format_for,
    generate_case,
    generate_content,
    mutate_case,
)
from behaves_like.grammar import CONTENT_FORMATS, FlagSpec, Grammar, PositionalSpec, ValueSpec
from behaves_like.model import Case

GRAMMAR = Grammar(
    flags=(
        FlagSpec(("-r", "--reverse")),
        FlagSpec(("-k", "--key"), ValueSpec("int", min=1, max=5)),
        FlagSpec(("-t",), ValueSpec("char", chars=",;:")),
        FlagSpec(("--mode",), ValueSpec("choice", choices=("plain", "boxed"))),
        FlagSpec(("-o",), ValueSpec("file", role="output")),
        FlagSpec(("--vars",), ValueSpec("file", format="kv")),
        FlagSpec(("--ratio",), ValueSpec("float", min=0, max=1)),
    ),
    positionals=(PositionalSpec("FILE", ValueSpec("file", format="csv"), 0, 2),),
    stdin_format="lines",
    words=("apple", "Banana", "42"),
)


def cases(seed: int, count: int, grammar: Grammar = GRAMMAR) -> list[Case]:
    rng = random.Random(seed)
    return [generate_case(grammar, rng) for _ in range(count)]


def test_generation_is_deterministic_for_a_seed() -> None:
    assert cases(7, 60) == cases(7, 60)
    assert cases(7, 60) != cases(8, 60)


def test_generated_cases_use_the_declared_interface() -> None:
    names = {name for flag in GRAMMAR.flags for name in flag.names}
    seen: set[str] = set()
    with_file = with_stdin = with_missing = 0
    for case in cases(1, 600):
        assert all(isinstance(arg, str) and "\0" not in arg for arg in case.args)
        seen.update(arg.split("=")[0] for arg in case.args if arg.split("=")[0] in names)
        with_file += bool(case.files)
        with_stdin += bool(case.stdin)
        with_missing += any(arg.startswith("missing") for arg in case.args)
    assert seen == names  # every spelling of every flag is produced
    assert with_file > 100 and with_stdin > 100  # both input channels are exercised
    assert 0 < with_missing < 100  # a few operands name files that do not exist


def test_values_follow_their_kind_with_a_few_invalid_ones() -> None:
    keys: list[str] = []
    modes: list[str] = []
    for case in cases(3, 3000):
        for index, arg in enumerate(case.args[:-1]):
            if arg in ("-k", "--key"):
                keys.append(case.args[index + 1])
            if arg == "--mode":
                modes.append(case.args[index + 1])
    valid = [key for key in keys if key.isdigit() and 1 <= int(key) <= 5]
    assert len(valid) > 0.8 * len(keys) and len(valid) < len(keys)
    assert {"1", "5"} <= set(valid)  # the bounds are tried
    good = [mode for mode in modes if mode in ("plain", "boxed")]
    assert len(good) > 0.85 * len(modes) and len(good) < len(modes)


@pytest.mark.parametrize("fmt", [f for f in CONTENT_FORMATS if f != "none"])
def test_content_generation_per_format(fmt: str) -> None:
    rng = random.Random(11)
    samples = [generate_content(fmt, GRAMMAR, rng, ";") for _ in range(300)]
    assert all(isinstance(sample, bytes) and len(sample) <= MAX_CONTENT for sample in samples)
    assert len(set(samples)) > 150
    assert any(sample == b"" for sample in samples)  # the empty input is tried
    assert any(
        sample and not sample.endswith(b"\n") for sample in samples
    )  # so is no final newline
    if fmt == "json":
        parsed = 0
        for sample in samples:
            try:
                json.loads(sample)
                parsed += 1
            except ValueError:
                pass
        assert 150 < parsed < 300  # mostly well-formed, some syntax errors
    if fmt == "delimited":
        assert sum(b";" in sample for sample in samples) > 150


def test_large_inputs_are_generated_but_capped() -> None:
    rng = random.Random(5)
    sizes = [len(generate_content("lines", GRAMMAR, rng)) for _ in range(2000)]
    assert max(sizes) <= MAX_CONTENT
    assert sum(size > 16_000 for size in sizes) >= 10  # large inputs are part of the mix
    assert sum(size < 200 for size in sizes) > 1000  # but most inputs are small


def test_mutation_is_deterministic_and_changes_the_case() -> None:
    seed = Case(("-k", "2", "in.csv"), b"b 2\na 1\n", (("in.csv", b"x,y\n1,2\n"),))

    def run(seed_value: int) -> list[Case]:
        rng = random.Random(seed_value)
        return [mutate_case(seed, GRAMMAR, rng) for _ in range(200)]

    first = run(2)
    assert first == run(2)
    assert sum(mutant != seed for mutant in first) >= 195
    assert any(mutant.args != seed.args for mutant in first)
    assert any(mutant.stdin != seed.stdin for mutant in first)
    assert any(dict(mutant.files).get("in.csv", b"x,y\n1,2\n") != b"x,y\n1,2\n" for mutant in first)


@settings(max_examples=60, deadline=None)
@given(
    st.integers(0, 10_000),
    st.lists(st.text("-abk=2,; \n", max_size=6), max_size=4),
    st.binary(max_size=200),
    st.sampled_from(list(CONTENT_FORMATS)),
)
def test_mutation_accepts_any_case(seed: int, args: list[str], stdin: bytes, fmt: str) -> None:
    grammar = Grammar(
        flags=GRAMMAR.flags, positionals=GRAMMAR.positionals, stdin_format=fmt, words=GRAMMAR.words
    )
    case = Case(tuple(arg.replace("\0", "") for arg in args), stdin, (("in.csv", stdin),))
    rng = random.Random(seed)
    for _ in range(5):
        case = mutate_case(case, grammar, rng, [Case((), b"other\nlines\n")])
        assert len(case.stdin) <= MAX_CONTENT
        assert all(len(content) <= MAX_CONTENT for _, content in case.files)
        assert all("\0" not in arg for arg in case.args)
        assert Case.from_json(case.to_json()) == case


def test_json_mutation_keeps_most_documents_parseable() -> None:
    grammar = Grammar(stdin_format="json")
    seed = Case((), b'[{"id": 1, "name": "ann", "tags": ["a", "b"]}, {"id": 2, "name": null}]')
    rng = random.Random(4)
    mutants = [mutate_case(seed, grammar, rng) for _ in range(300)]
    parsed = 0
    for mutant in mutants:
        try:
            json.loads(mutant.stdin)
            parsed += 1
        except ValueError:
            pass
    assert 150 < parsed < 300
    assert len({mutant.stdin for mutant in mutants}) > 150


def test_file_format_comes_from_the_argument_that_names_the_file() -> None:
    case = Case(
        ("--vars", "settings.conf", "table.csv", "notes.txt"),
        b"",
        (("notes.txt", b""), ("settings.conf", b""), ("table.csv", b"")),
    )
    assert content_format_for("settings.conf", case, GRAMMAR) == ("kv", ",")
    assert content_format_for("table.csv", case, GRAMMAR) == ("csv", ",")
    assert content_format_for("unnamed.json", case, GRAMMAR)[0] == "json"
    assert content_format_for("unnamed.tsv", case, GRAMMAR) == ("delimited", "\t")
    assert content_format_for("unnamed", case, GRAMMAR)[0] == "lines"


def test_grammar_without_flags_or_stdin_still_generates() -> None:
    empty = Grammar(stdin_format="none")
    generated = cases(1, 200, empty)
    assert all(not case.stdin and not case.files for case in generated)
    # nothing is known about the interface: no arguments, or the probes for usage errors
    assert {arg for case in generated for arg in case.args} <= {"-Z", "--bogus", "--"}
    assert sum(not case.args for case in generated) > 150
    rng = random.Random(1)
    assert mutate_case(Case(), empty, rng) == Case()


def test_required_flag_is_nearly_always_present() -> None:
    grammar = Grammar(
        flags=(
            FlagSpec(("-f", "--fields"), ValueSpec("string", examples=("1", "2-")), required=True),
            FlagSpec(("-s",)),
        ),
        stdin_format="lines",
    )
    generated = cases(9, 400, grammar)
    with_fields = sum(any(arg.startswith(("-f", "--fields")) for arg in c.args) for c in generated)
    assert 360 <= with_fields < 400  # present almost always, absent often enough to test that


def test_example_lines_make_up_most_of_line_content() -> None:
    lines = ("2024-02-29", "31.01.2021", "1999-12-31")
    grammar = Grammar(stdin_format="lines", words=("pear",), lines=lines)
    produced = [
        line
        for case in cases(11, 200, grammar)
        for line in case.stdin.decode("utf-8", "surrogateescape").split("\n")
        if line
    ]
    share = sum(line in lines for line in produced) / len(produced)
    assert 0.5 < share < 0.9  # most lines are well-formed, the rest still probe other input
    tabular = Grammar(stdin_format="csv", lines=lines)
    assert not any(case.stdin.startswith(b"2024-02-29\n31.01") for case in cases(11, 50, tabular))
