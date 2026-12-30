"""The README shows real output: the quickstart is run here and the tables are compared
with the committed benchmark results, so that the document cannot drift from the code."""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

import pytest

from behaves_like.benchmark import render_markdown, summarize
from behaves_like.cli import main
from behaves_like.discover import load_spec

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text()
RESULTS = ROOT / "bench" / "results"


def blocks(kind: str) -> dict[str, str]:
    """The fenced blocks that follow a ``<!-- kind: name -->`` marker, by name."""
    pattern = re.compile(rf"<!-- {kind}: (\w+) -->\n```\w*\n(.*?)\n```", re.DOTALL)
    return dict(pattern.findall(README))


def between(begin: str, end: str) -> str:
    return README[README.index(begin) + len(begin) : README.index(end)]


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A working directory that looks like a fresh clone to the README's commands."""
    (tmp_path / "bench").symlink_to(ROOT / "bench")
    monkeypatch.chdir(tmp_path)
    # "python3" in the commands is the interpreter that runs the tests
    interpreter = os.path.dirname(sys.executable)
    monkeypatch.setenv("PATH", interpreter + os.pathsep + os.environ.get("PATH", ""))
    return tmp_path


def test_quickstart_output_is_what_the_commands_print(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commands, outputs = blocks("command"), blocks("output")
    assert list(commands) == list(outputs) == ["seeds", "generated", "replay"]
    statuses = {}
    for name, command in commands.items():
        argv = shlex.split(command.replace("\\\n", " "))
        assert argv[0] == "behaves-like"
        statuses[name] = main(argv[1:])
        assert capsys.readouterr().out.rstrip("\n") == outputs[name], name
    assert statuses == {"seeds": 0, "generated": 1, "replay": 0}


def test_the_excerpt_on_the_first_screen_is_part_of_the_quickstart_output() -> None:
    excerpts = blocks("excerpt")
    assert list(excerpts) == ["generated"]
    assert excerpts["generated"] in blocks("output")["generated"]
    assert README.index("<!-- excerpt: generated -->") < README.index("\n## ")


def test_the_figure_shown_is_the_committed_one_and_its_command_is_given() -> None:
    assert README.count("](bench/results/detection.svg)") == 1
    assert (RESULTS / "detection.svg").is_file()  # tests/test_figure.py keeps it current
    command = (
        "python3 -m behaves_like.figure bench/results/results.json bench/results/detection.svg"
    )
    assert command in README


def test_code_blocks_fit_the_width_at_which_the_repository_page_cuts_them_off() -> None:
    documents = [ROOT / "README.md", ROOT / "CONTRIBUTING.md", ROOT / "CHANGELOG.md"]
    documents += sorted((ROOT / "docs").glob("*.md")) + sorted((ROOT / "examples").glob("*.md"))
    too_wide = []
    for document in documents:
        fenced = False
        for number, line in enumerate(document.read_text().splitlines(), start=1):
            if line.startswith("```"):
                fenced = not fenced
            elif fenced and len(line) > 88:
                too_wide.append(f"{document.relative_to(ROOT)}:{number} ({len(line)} characters)")
    assert not too_wide


def _anchors(text: str) -> set[str]:
    """The anchors GitHub gives the headings of a Markdown document."""
    found = set()
    for heading in re.findall(
        r"^#+\s+(.*)$", re.sub(r"```.*?```", "", text, flags=re.DOTALL), re.M
    ):
        title = re.sub(r"[`*_]", "", heading).strip().lower()
        found.add(re.sub(r"[^\w\- ]", "", title).replace(" ", "-"))
    return found


def test_relative_links_and_anchors_in_the_markdown_files_resolve() -> None:
    documents = [ROOT / "README.md", ROOT / "CONTRIBUTING.md", ROOT / "CHANGELOG.md"]
    documents += sorted((ROOT / "docs").glob("*.md")) + sorted((ROOT / "examples").glob("*.md"))
    documents += sorted((ROOT / "bench").rglob("*.md"))
    broken = []
    for document in documents:
        prose = re.sub(r"```.*?```", "", document.read_text(), flags=re.DOTALL)
        for target in re.findall(r"\]\(([^)\s]+)\)", prose):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            path, _, anchor = target.partition("#")
            destination = document if not path else document.parent / path
            if not destination.exists():
                broken.append(f"{document.relative_to(ROOT)}: {target} (no such file)")
            elif (
                anchor
                and destination.suffix == ".md"
                and anchor not in _anchors(destination.read_text())
            ):
                broken.append(f"{document.relative_to(ROOT)}: {target} (no such heading)")
    assert not broken


def test_every_number_in_the_technical_report_is_in_the_committed_results() -> None:
    paper = (ROOT / "docs" / "PAPER.md").read_text()
    body, references = paper.split("\n## References\n", 1)
    results = (RESULTS / "results.md").read_text()
    numbers = set(re.findall(r"\d+\.\d+|\d{2,}", body))
    assert len(numbers) > 20
    assert not sorted(number for number in numbers if number not in results)
    assert len(re.findall(r"^\d\. ", references, re.M)) == len(set(re.findall(r"\[(\d)\]", body)))


def test_python_example_runs(checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (source,) = re.findall(r"```python\n(.*?)\n```", README, re.DOTALL)
    scope: dict[str, object] = {}
    exec(compile(source, "README.md", "exec"), scope)
    printed = capsys.readouterr().out.splitlines()
    assert printed[0].startswith("False 0.") and "stdout:content" in printed[1]
    assert scope["again"].agrees  # type: ignore[attr-defined]


def test_spec_example_is_a_valid_spec_taken_from_the_fixture(tmp_path: Path) -> None:
    (source,) = re.findall(r"```toml\n(.*?)\n```", README, re.DOTALL)
    (tmp_path / "spec.toml").write_text(source)
    shown = load_spec(tmp_path / "spec.toml")
    whole = load_spec(ROOT / "bench" / "programs" / "linesort" / "spec.toml")
    assert {flag.names for flag in shown.flags} <= {flag.names for flag in whole.flags}
    assert shown.positionals == whole.positionals and shown.stdin_format == whole.stdin_format
    assert shown.seeds and set(shown.seeds) <= set(whole.seeds)
    assert set(shown.words) <= set(whole.words)


def test_evaluation_tables_are_the_committed_benchmark_output() -> None:
    tables = between("<!-- results: begin -->\n", "<!-- results: end -->")
    assert tables == (RESULTS / "results.md").read_text()
    command = "behaves-like bench --budget 400 --runs 3"
    assert f"```bash\n{command}\n```" in README and f"`{command}`" in tables


def test_every_number_in_the_reading_of_the_tables_is_in_the_tables() -> None:
    reading = between("<!-- reading: begin -->", "<!-- reading: end -->")
    tables = (RESULTS / "results.md").read_text()
    known = set(re.findall(r"\d+(?:\.\d+)?", tables))
    quoted = re.findall(r"\d+(?:\.\d+)?", reading)
    assert len(quoted) >= 10, "the reading should point at the numbers it talks about"
    assert [number for number in quoted if number not in known] == []


def test_committed_tables_follow_from_the_committed_records() -> None:
    result = json.loads((RESULTS / "results.json").read_text())
    assert render_markdown(result) == (RESULTS / "results.md").read_text()
    assert summarize(result["programs"], result["config"]["budgets"]) == result["summary"]
    programs = sorted(p.name for p in (ROOT / "bench" / "programs").iterdir() if p.is_dir())
    assert [p["name"] for p in result["programs"]] == programs
    for program in result["programs"]:
        manifest = json.loads(
            (ROOT / "bench" / "programs" / program["name"] / "manifest.json").read_text()
        )
        truths = [c["truth"] for c in manifest["candidates"]]
        assert program["candidates"] == {
            "divergent": truths.count("divergent"),
            "equivalent": truths.count("equivalent"),
        }


def test_installed_program_section_matches_the_committed_reports() -> None:
    installed = RESULTS / "installed"
    section = between("### Installed programs", "## Design")
    assert blocks("installed")["versions"] == (installed / "versions.txt").read_text().rstrip("\n")
    rows = re.findall(r"\| (dash|bash) builtin \| (\d+) \| (\S+ = \S+) \| (\S+ = \S+) \|", section)
    assert [shell for shell, *_ in rows] == ["dash", "bash"]
    for shell, count, classes, inputs in rows:
        report = (installed / f"printf-{shell}.report.txt").read_text()
        assert f"divergences: {count} distinct" in report
        assert re.search(rf"classes agreeing: +{re.escape(classes)} ", report)
        assert re.search(rf"inputs agreeing: +{re.escape(inputs)} ", report)
    reports = "".join(p.read_text() for p in sorted(installed.glob("*.report.txt")))
    reproducers = re.findall(r"`(args=\[[^`]*\])`", section)
    assert reproducers and all(f": {r}\n" in reports for r in reproducers)
    share = re.search(r"accounts for (\d+) of the (\d+) inputs", section)
    assert share is not None
    assert f"seen on {share[1]} input(s)" in reports and f"inputs: {share[2]} " in reports


def test_commands_and_options_named_in_the_readme_exist() -> None:
    import argparse

    from behaves_like.cli import build_parser

    actions = build_parser()._subparsers._group_actions  # type: ignore[union-attr]
    subparsers = next(a for a in actions if isinstance(a, argparse._SubParsersAction)).choices
    options = {
        name: {text for action in parser._actions for text in action.option_strings}
        for name, parser in subparsers.items()
    }
    section = README.split("\n## Commands\n", 1)[1].split("\n## Writing a spec file\n", 1)[0]
    rows = re.findall(r"^\| `behaves-like (\w+) ([^`]*)` \|", section, re.M)
    assert [name for name, _ in rows] == list(options)  # every command, in the parser's order
    for name, usage in rows:
        for option in re.findall(r"(?<![\w-])--?[a-z][a-z-]*", usage):
            assert option in options[name], f"{name}: {option} is in the README only"
    paragraph = section.split("Useful options:", 1)[1].split("\n\n", 1)[0]
    named = set(re.findall(r"`(--[a-z][a-z-]*)", paragraph))
    assert len(named) >= 7
    for option in named:
        assert option in options["compare"], f"{option} is not an option of compare"
