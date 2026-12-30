"""Interface discovery: spec files, help text, seeds, and how the three are merged."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from behaves_like.discover import (
    SpecError,
    build_grammar,
    fetch_help,
    infer_content_format,
    load_seeds,
    load_spec,
    parse_help,
)
from behaves_like.grammar import Grammar
from behaves_like.model import Case, RunConfig

SPEC = """
version = 1

[stdin]
format = "delimited"
delimiter = ";"

[[flag]]
names = ["-n"]
required = true

[[flag]]
names = ["--sep"]
value = "char"
chars = ",;"

[[flag]]
names = ["-w", "--width"]
value = "int"
min = 1
max = 12

[[flag]]
names = ["--mode"]
value = "choice"
choices = ["plain", "boxed"]

[[positional]]
name = "FILE"
value = "file"
format = "csv"
min = 0
max = 2

[tokens]
words = ["alpha", "beta"]

[env]
SHOUT_COLOR = "never"

[[example]]
args = ["-n", "in.csv"]
stdin = "x;y\\n"
files = { "in.csv" = "a,b\\n1,2\\n" }
"""

ARGPARSE_HELP = """\
usage: linesort [-h] [-r] [-k N] [-t CHAR] [--mode {a,b}] [-o FILE] [--indent INDENT]
                [FILE ...]

Sort lines.

positional arguments:
  FILE                  files to sort

options:
  -h, --help            show this help message and exit
  -r, --reverse         reverse
  -k N, --key N         sort by field N
  -t CHAR               field separator
  --mode {a,b}          mode
  -o FILE, --output FILE
                        write result to FILE
  --indent INDENT       indent (default: 2)
"""

GNU_HELP = """\
Usage: colcut [OPTION]... [FILE]...
Print selected parts of lines.

  -f, --fields=LIST       select only these fields
  -d CHAR                 use CHAR as delimiter
  -s                      suppress lines without delimiter
      --complement        complement the selection
      --quote minimal|all  quoting
  -h, --help              show help
"""


def write(tmp_path: Path, text: str, name: str = "spec.toml") -> Path:
    path = tmp_path / name
    path.write_text(text)
    return path


def by_name(grammar: Grammar) -> dict[str, str | None]:
    return {
        name: (flag.value.kind if flag.value else None)
        for flag in grammar.flags
        for name in flag.names
    }


def test_spec_file_is_read_completely(tmp_path: Path) -> None:
    grammar = load_spec(write(tmp_path, SPEC))
    assert by_name(grammar) == {
        "-n": None,
        "--sep": "char",
        "-w": "int",
        "--width": "int",
        "--mode": "choice",
    }
    assert [flag.required for flag in grammar.flags] == [True, False, False, False]
    width = next(f for f in grammar.flags if "-w" in f.names).value
    assert width is not None and (width.min, width.max) == (1.0, 12.0)
    assert (grammar.stdin_format, grammar.stdin_delimiter) == ("delimited", ";")
    positional = grammar.positionals[0]
    assert (positional.name, positional.min, positional.max) == ("FILE", 0, 2)
    assert (positional.value.kind, positional.value.format) == ("file", "csv")
    assert grammar.words == ("alpha", "beta") and grammar.env == (("SHOUT_COLOR", "never"),)
    assert grammar.seeds == (Case(("-n", "in.csv"), b"x;y\n", (("in.csv", b"a,b\n1,2\n"),)),)


def test_the_documented_example_and_every_fixture_spec_load(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parent.parent
    (source,) = re.findall(r"```toml\n(.*?)\n```", (root / "docs" / "SPEC.md").read_text(), re.S)
    documented = load_spec(write(tmp_path, source))
    long_names = [flag.names[-1] for flag in documented.flags]
    assert long_names == ["--reverse", "--key", "--separator", "--total", "--output"]
    assert documented.env == (("LINESORT_COLUMNS", "80"),) and len(documented.seeds) == 2
    assert documented.lines == ("apple 10", "Apple 9")
    specs = sorted(root.glob("bench/programs/*/spec.toml")) + sorted(root.glob("examples/*/*.toml"))
    assert len(specs) >= 9
    for path in specs:
        grammar = load_spec(path)
        assert grammar.flags or grammar.positionals, path
        assert grammar.seeds, f"{path}: a spec in this repository comes with examples"


def test_json_spec_is_equivalent_to_toml(tmp_path: Path) -> None:
    import tomllib

    as_json = write(tmp_path, json.dumps(tomllib.loads(SPEC)), "spec.json")
    assert load_spec(as_json) == load_spec(write(tmp_path, SPEC))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("version = 1", "version = 7"), "version must be 1"),
        (('names = ["-n"]', 'names = ["-n"]\ncolour = "red"'), "unknown key(s): colour"),
        (("required = true", 'required = "yes"'), "required must be true or false"),
        (('words = ["alpha", "beta"]', 'lines = ["a\\nb"]'), "lines must not contain line breaks"),
        (('value = "int"', 'value = "integer"'), "value must be one of"),
        (('choices = ["plain", "boxed"]', "choices = []"), "no choices"),
        (("min = 1\nmax = 12", "min = 13\nmax = 12"), "min greater than max"),
        (('names = ["--sep"]', 'names = ["-n"]'), "repeats -n"),
        (('names = ["-n"]', 'names = ["-n"]\nchoices = ["a"]'), "switch"),
        (('format = "csv"', 'format = "yaml"'), "format must be one of"),
        (('names = ["-w", "--width"]', 'names = ["width"]'), "option spellings"),
        (("[stdin]", "[stdin]\nencoding = 1"), "unknown key(s): encoding"),
    ],
)
def test_spec_errors_name_the_file_and_the_problem(
    tmp_path: Path, change: tuple[str, str], message: str
) -> None:
    assert change[0] in SPEC
    path = write(tmp_path, SPEC.replace(*change))
    with pytest.raises(SpecError) as caught:
        load_spec(path)
    assert str(path) in str(caught.value) and message in str(caught.value)


def test_spec_that_is_not_toml_or_missing(tmp_path: Path) -> None:
    with pytest.raises(SpecError, match="not valid TOML"):
        load_spec(write(tmp_path, "version = = 1"))
    with pytest.raises(SpecError, match="cannot read spec"):
        load_spec(tmp_path / "absent.toml")


def test_argparse_help_is_understood() -> None:
    grammar = parse_help(ARGPARSE_HELP)
    assert by_name(grammar) == {
        "-r": None,
        "--reverse": None,
        "-k": "int",
        "--key": "int",
        "-t": "char",
        "--mode": "choice",
        "-o": "file",
        "--output": "file",
        "--indent": "int",
    }
    output = next(f for f in grammar.flags if "-o" in f.names).value
    mode = next(f for f in grammar.flags if "--mode" in f.names).value
    assert output is not None and output.role == "output"
    assert mode is not None and mode.choices == ("a", "b")
    (positional,) = grammar.positionals
    assert (positional.name, positional.value.kind, positional.min, positional.max) == (
        "FILE",
        "file",
        0,
        3,
    )


def test_gnu_style_help_is_understood() -> None:
    grammar = parse_help(GNU_HELP)
    assert by_name(grammar) == {
        "-f": "string",
        "--fields": "string",
        "-d": "char",
        "-s": None,
        "--complement": None,
        "--quote": "choice",
    }
    quote = next(f for f in grammar.flags if "--quote" in f.names).value
    assert quote is not None and quote.choices == ("minimal", "all")
    assert [(p.name, p.min, p.max) for p in grammar.positionals] == [("FILE", 0, 3)]


def test_required_positional_and_usage_only_flags() -> None:
    grammar = parse_help("usage: tmpl [-n] [--sep CHAR] TEMPLATE_FILE\n")
    assert by_name(grammar) == {"-n": None, "--sep": "char"}
    assert [(p.name, p.value.kind, p.min, p.max) for p in grammar.positionals] == [
        ("TEMPLATE_FILE", "file", 1, 1)
    ]


@given(st.text(max_size=300))
def test_parse_help_never_raises(text: str) -> None:
    grammar = parse_help(text)
    assert isinstance(grammar, Grammar) and grammar.notes


def test_fetch_help_runs_the_command(reference_cmd: str, fast: RunConfig) -> None:
    text = fetch_help(reference_cmd, fast)
    assert text.startswith("usage: shout")
    assert fetch_help("definitely-not-a-command-xyz", fast) == ""


def test_seed_directory(seeds_dir: Path, tmp_path: Path) -> None:
    seeds = load_seeds(seeds_dir)
    assert seeds == (Case(("-n",), b"one\ntwo\n"), Case((), b"alpha\nbeta\ngamma\n"))
    (seeds_dir / "broken.case.json").write_text("[1, 2]")
    with pytest.raises(SpecError, match="not a valid case file"):
        load_seeds(seeds_dir)
    with pytest.raises(SpecError, match="seed directory not found"):
        load_seeds(tmp_path / "nowhere")


@pytest.mark.parametrize(
    ("samples", "expected"),
    [
        ([b'[{"a": 1}]', b'{"b": 2}\n'], ("json", ",")),
        ([b"a,b\n1,2\n"], ("csv", ",")),
        ([b"a\tb\nc\td\n"], ("delimited", "\t")),
        ([b"k=v\nx = y\n"], ("kv", ",")),
        ([b"hello world\nsecond line\n"], ("lines", ",")),
        ([b"", b"  \n"], ("lines", ",")),
        ([b"{not json"], ("lines", ",")),
    ],
)
def test_content_format_inference(samples: list[bytes], expected: tuple[str, str]) -> None:
    assert infer_content_format(samples) == expected


def test_sources_are_merged_with_spec_first(
    reference_cmd: str, seeds_dir: Path, tmp_path: Path, fast: RunConfig
) -> None:
    spec = write(
        tmp_path,
        'version = 1\n[[flag]]\nnames = ["--sep"]\nvalue = "choice"\nchoices = [":", "-"]\n',
    )
    (seeds_dir / "extra.case.json").write_text('{"args": ["--quiet"], "stdin": "a,b\\n1,2\\n"}')
    grammar = build_grammar(reference_cmd, spec, seeds_dir, fast)
    kinds = by_name(grammar)
    assert kinds["--sep"] == "choice"  # the spec entry wins over the help text's CHAR
    assert kinds["-n"] is None and kinds["-r"] is None  # found in the help text
    assert "--quiet" in kinds  # seen only in a seed
    assert {flag.source for flag in grammar.flags} == {"spec", "help", "seed"}
    assert [p.name for p in grammar.positionals] == ["FILE"]
    assert len(grammar.seeds) == 3 and "alpha" in grammar.words
    assert any(note.startswith("help:") for note in grammar.notes)

    silent = build_grammar(reference_cmd, spec, None, fast, use_help=False)
    assert by_name(silent) == {"--sep": "choice"} and silent.positionals == ()


def test_stdin_format_is_inferred_from_seeds_unless_the_spec_sets_it(
    reference_cmd: str, tmp_path: Path, fast: RunConfig
) -> None:
    seeds = tmp_path / "csv-seeds"
    seeds.mkdir()
    (seeds / "table.csv").write_text("id,name\n1,ann\n2,bob\n")
    assert build_grammar(reference_cmd, None, seeds, fast).stdin_format == "csv"
    spec = write(tmp_path, 'version = 1\n[stdin]\nformat = "text"\n')
    assert build_grammar(reference_cmd, spec, seeds, fast).stdin_format == "text"


def test_spec_can_turn_help_discovery_off(
    reference_cmd: str, tmp_path: Path, fast: RunConfig
) -> None:
    spec = write(tmp_path, 'version = 1\nhelp = false\n[[flag]]\nnames = ["-n"]\n')
    assert by_name(build_grammar(reference_cmd, spec, None, fast)) == {"-n": None}
