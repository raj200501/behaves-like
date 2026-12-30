"""docs/SCHEMA.md names every key the tool writes, and the tool writes every key it names."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from behaves_like.cli import main

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = (ROOT / "docs" / "SCHEMA.md").read_text()
OPTIONAL = ("present when", "present and true", "omitted when", "report only", "present only")
FAST = ["--clock-wait", "0", "--timeout", "30"]  # see GENEROUS in conftest.py


def rows(heading: str) -> dict[str, str]:
    """The first table under a heading: the first cell of each row and its meaning."""
    section = SCHEMA.split(f"\n{heading}\n", 1)[1]
    table = re.search(r"\| key \| type \| meaning \|\n\|[-|]+\|\n((?:\|.*\n)+)", section)
    assert table is not None, heading
    found = {}
    for row in table.group(1).splitlines():
        cells = [cell.strip() for cell in row.strip("|").split(" | ", 2)]
        found[cells[0]] = cells[2]
    return found


def names(text: str) -> set[str]:
    return set(re.findall(r"`([^`]+)`", text))


def check(actual: dict[str, Any], heading: str) -> None:
    table = rows(heading)
    every = set().union(*(names(cell) for cell in table))
    required = set().union(
        *(names(cell) for cell, meaning in table.items() if not any(m in meaning for m in OPTIONAL))
    )
    assert set(actual) <= every, f"{heading}: not documented: {sorted(set(actual) - every)}"
    assert required <= set(actual), f"{heading}: absent: {sorted(required - set(actual))}"


def listed(heading: str, key: str) -> set[str]:
    """The names that the meaning of one row lists for a nested object."""
    return names(rows(heading)[f"`{key}`"])


def test_the_report_and_the_suites_have_the_documented_keys(
    capsys: pytest.CaptureFixture[str],
    reference_cmd: str,
    divergent_cmd: str,
    seeds_dir: Path,
    tmp_path: Path,
) -> None:
    out = tmp_path / "out"
    code = main(
        [
            *("compare", "--reference", reference_cmd, "--candidate", divergent_cmd),
            *("--seeds", str(seeds_dir), "--budget", "40", "--format", "json"),
            *("--out", str(out), *FAST),
        ]
    )
    assert code == 1
    report = json.loads(capsys.readouterr().out)
    check(report, "## Report: `behaves-like/report/1`")
    assert set(report["config"]) <= listed("## Report: `behaves-like/report/1`", "config")
    assert set(report["strength"]) <= listed("## Report: `behaves-like/report/1`", "strength")
    assert set(report["runs"]) == listed("## Report: `behaves-like/report/1`", "runs")
    for entry in report["classes"]:
        assert set(entry) == listed("## Report: `behaves-like/report/1`", "classes")
    example = json.loads(
        SCHEMA.split("### `score`\n", 1)[1].split("```json\n", 1)[1].split("```")[0]
    )
    assert set(report["score"]) - {"zero_failure_bound"} == set(example)
    assert set(report["score"]["classes"]) == set(example["classes"])
    assert set(report["score"]["cases"]) == set(example["cases"])

    assert report["findings"]
    for finding in report["findings"]:
        check(finding, "### Finding")
        check(finding["reproducer"], "### Input (`input`, `reproducer`)")
        check(finding["expected"], "### Observation (`expected`, `actual`)")
        check(finding["actual"], "### Observation (`expected`, `actual`)")
        for difference in finding["differences"]:
            assert set(difference) == {"aspect", "kind", "detail"}

    for name in ("suite.json", "regression.suite.json"):
        suite = json.loads((out / name).read_text())
        check(suite, "## Suite: `behaves-like/suite/1`")
        assert set(suite["config"]) <= listed("## Suite: `behaves-like/suite/1`", "config")
        assert set(suite["grammar"]) <= listed("## Suite: `behaves-like/suite/1`", "grammar")
        for entry in suite["classes"]:
            assert set(entry) == listed("## Suite: `behaves-like/suite/1`", "classes")
        for case in suite["cases"]:
            check(case, "### Case")
            check(case["input"], "### Input (`input`, `reproducer`)")
            check(case["expected"], "### Observation (`expected`, `actual`)")


def test_the_committed_benchmark_results_have_the_documented_keys() -> None:
    results = json.loads((ROOT / "bench" / "results" / "results.json").read_text())
    heading = "## Benchmark results: `behaves-like/bench/1`"
    check(results, heading)
    for key in ("config", "environment", "summary"):
        assert set(results[key]) == listed(heading, key), key
    prose = SCHEMA.split(f"\n{heading}\n", 1)[1]
    program = names(prose.split("A program entry has", 1)[1].split("\n\n", 1)[0])
    run = names(prose.split("A run is one suite", 1)[1].split("A candidate record has", 1)[0])
    candidate = names(prose.split("A candidate record has", 1)[1].split("\n\n", 1)[0])
    for entry in results["programs"]:
        assert set(entry) <= program, sorted(set(entry) - program)
        for record in entry["runs"]:
            assert set(record) <= run, sorted(set(record) - run)
            for graded in record["candidates"]:
                assert set(graded) <= candidate, sorted(set(graded) - candidate)
