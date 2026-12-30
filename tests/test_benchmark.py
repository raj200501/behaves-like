"""The evaluation harness on a tiny fixture directory, and its aggregation on fixed records."""

from __future__ import annotations

import json
import textwrap
from pathlib import Path
from typing import Any

import pytest

from behaves_like.benchmark import BENCH_SCHEMA, render_markdown, run_bench, summarize
from behaves_like.cli import main
from conftest import REFERENCE


def fixture_programs(root: Path) -> Path:
    """One fixture program: the shout utility, one planted divergence, one equal copy."""
    program = root / "programs" / "shout"
    (program / "variants").mkdir(parents=True)
    (program / "equivalents").mkdir()
    (program / "seeds").mkdir()
    source = textwrap.dedent(REFERENCE).lstrip()
    planted = source.replace(
        "shown = index", "shown = len(lines) - index + 1 if reverse else index"
    )
    assert planted != source
    (program / "reference.py").write_text(source)
    (program / "variants" / "v1.py").write_text(planted)
    (program / "equivalents" / "e1.py").write_text(source)
    (program / "seeds" / "plain.txt").write_text("alpha\nbeta\ngamma\n")
    manifest = {
        "name": "shout",
        "summary": "Uppercases lines.",
        "reference": "reference.py",
        "seeds": "seeds",
        "nondeterminism": [],
        "candidates": [
            {
                "id": "v1-numbers-before-reversing",
                "path": "variants/v1.py",
                "truth": "divergent",
                "category": "flag-handling",
                "subtlety": 2,
                "description": "-r with -n numbers the lines before reversing them.",
                "witness": {"args": ["-n", "-r"], "stdin": "a\nb\n", "files": {}},
            },
            {"id": "e1-copy", "path": "equivalents/e1.py", "truth": "equivalent"},
        ],
    }
    (program / "manifest.json").write_text(json.dumps(manifest))
    return root / "programs"


def test_bench_measures_a_fixture_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    programs = fixture_programs(tmp_path)
    out = tmp_path / "out"
    assert run_bench(programs, budget=40, runs=2, jobs=2, out=out) == 0
    printed = capsys.readouterr().out
    result = json.loads((out / "results.json").read_text())
    assert (out / "results.md").read_text() == printed == render_markdown(result)
    assert result["schema"] == BENCH_SCHEMA
    assert result["config"] == {
        "budget": 40,
        "runs": 2,
        "jobs": 2,
        "smoke": False,
        "budgets": [25, 40],
    }
    (program,) = result["programs"]
    assert program["candidates"] == {"divergent": 1, "equivalent": 1}
    assert [(r["strategy"], r["seed"]) for r in program["runs"]] == [
        ("novelty", 0),
        ("novelty", 1),
        ("random", 0),
        ("random", 1),
    ]
    for run in program["runs"]:
        assert run["inputs"] == 40 and run["flaky_inputs"] == 0
        assert run["classes"]["25"] <= run["classes"]["40"] and run["classes"]["40"] >= 3
        assert sum(run["saturation"]) == run["classes"]["40"]
        divergent, equivalent = run["candidates"]
        assert equivalent["failing_inputs"] == equivalent["failing_inputs_unmasked"] == 0
        assert equivalent["first_failure"] is None
        assert equivalent["budgets"]["40"] == {
            "class_score": 1.0,
            "class_width": 0.0,
            "case_score": 1.0,
            "case_width": 0.0,
        }
        if divergent["first_failure"] is not None:
            assert 1 <= divergent["first_failure"] <= 40 and divergent["failing_inputs"] >= 1
            assert divergent["budgets"]["40"]["class_score"] < 1.0
    summary = result["summary"]
    assert summary["false_alarms"]["equivalent_gradings"] == 4
    assert summary["false_alarms"]["flagged_with_masking"] == 0
    assert summary["false_alarms"]["inputs_graded"] == 160
    assert summary["variants"]["total"] == 1
    for strategy in ("novelty", "random"):
        assert set(summary["detection"][strategy]) == {"25", "40"}
        assert summary["detection"][strategy]["25"] <= summary["detection"][strategy]["40"]
    for finding in program["reproducers"]:
        assert finding["candidate"] == "v1-numbers-before-reversing" and finding["one_minimal"]
        assert finding["size"] <= finding["original_size"]
    assert "| strategy | 25 | 40 |" in printed and "Run time:" in printed
    assert "| flag-handling | 1 | " in printed and "in each run (all programs)" in printed
    assert program["minimization"]["runs"] > 0 or not program["reproducers"]


def test_bench_smoke_mode_is_small_and_skips_minimization(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    programs = fixture_programs(tmp_path)
    out = tmp_path / "out"
    status = main(["bench", "--programs", str(programs), "--smoke", "--out", str(out)])
    assert status == 0
    result = json.loads((out / "smoke.json").read_text())
    assert result["config"]["smoke"] and result["config"]["runs"] == 1
    assert result["config"]["budget"] == 60
    assert result["programs"][0]["reproducers"] == [] and "reproducers" not in result["summary"]
    assert "Minimized reproducers" not in capsys.readouterr().out


def test_bench_without_fixture_programs_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_bench(tmp_path) == 2
    assert "no fixture programs found" in capsys.readouterr().err
    programs = fixture_programs(tmp_path)
    assert run_bench(programs, only=["other"]) == 2


def record(strategy: str, seed: int, found: dict[str, int | None]) -> dict[str, Any]:
    """One run record with the given first failing input per variant (None: not detected)."""
    budgets = {
        "10": {"class_score": 0.5, "class_width": 0.4, "case_score": 0.9, "case_width": 0.2},
        "20": {"class_score": 1.0, "class_width": 0.0, "case_score": 1.0, "case_width": 0.0},
    }
    candidates = [
        {
            "id": name,
            "truth": "divergent",
            "category": "edge-case",
            "subtlety": 1 if name == "easy" else 3,
            "first_failure": first,
            "failing_inputs": 0 if first is None else 2,
            "failing_inputs_unmasked": 0 if first is None else 2,
            "failing_inputs_unconfirmed": 0 if first is None else 2,
            "confirmation_runs": 0,
            "budgets": budgets,
        }
        for name, first in found.items()
    ]
    candidates.append(
        {
            "id": "same",
            "truth": "equivalent",
            "category": None,
            "subtlety": None,
            "first_failure": None,
            "failing_inputs": 0,
            "failing_inputs_unmasked": 3 if strategy == "random" else 0,
            "failing_inputs_unconfirmed": 1 if seed == 0 else 0,
            "confirmation_runs": 4,
            "budgets": budgets,
        }
    )
    return {
        "strategy": strategy,
        "seed": seed,
        "inputs": 20,
        "flaky_inputs": 0,
        "classes": {"10": 4, "20": 6 if strategy == "novelty" else 5},
        "saturation": [6 if strategy == "novelty" else 5],
        "masks": [],
        "reference_runs": 40,
        "confirmation_runs": 4,
        "explore_seconds": 1.0,
        "replay_seconds": 1.0,
        "candidates": candidates,
    }


def test_summary_of_fixed_records() -> None:
    runs = [
        record("novelty", 0, {"easy": 3, "hard": 15, "hidden": None}),
        record("novelty", 1, {"easy": 8, "hard": None, "hidden": None}),
        record("random", 0, {"easy": 12, "hard": None, "hidden": None}),
        record("random", 1, {"easy": 2, "hard": None, "hidden": None}),
    ]
    program = {
        "name": "p",
        "candidates": {"divergent": 3, "equivalent": 1},
        "runs": runs,
        "reproducers": [
            {"candidate": "easy", "original_size": 30, "size": 4, "tests": 20, "one_minimal": True},
            {"candidate": "hard", "original_size": 50, "size": 8, "tests": 60, "one_minimal": True},
        ],
        "minimization": {"seconds": 2.0, "runs": 240},
    }
    summary = summarize([program], [10, 20])
    assert summary["detection"]["novelty"] == {"10": 0.3333, "20": 0.5}
    assert summary["detection"]["random"] == {"10": 0.1667, "20": 0.3333}
    assert summary["detection_by_subtlety"]["novelty"] == {
        "1": {"variants": 1, "detected": 1.0},
        "2": {"variants": 0, "detected": None},
        "3": {"variants": 2, "detected": 0.25},
    }
    assert summary["classes"] == {
        "novelty": {"10": 4.0, "20": 6.0},
        "random": {"10": 4.0, "20": 5.0},
    }
    assert summary["detection_by_category"] == {
        "novelty": {"edge-case": {"variants": 3, "detected": 0.5}},
        "random": {"edge-case": {"variants": 3, "detected": 0.3333}},
    }
    assert summary["detection_per_run"] == {
        "novelty": [0.6667, 0.3333],
        "random": [0.3333, 0.3333],
    }
    assert summary["variants"] == {
        "total": 3,
        "novelty_more": 1,
        "random_more": 0,
        "always_detected": 1,
        "never_detected": ["p/hidden"],
    }
    assert summary["false_alarms"] == {
        "equivalent_gradings": 4,
        "flagged_with_masking": 0,
        "flagged_without_masking": 2,
        "flagged_unconfirmed": 2,
        "inputs_flagged_unconfirmed": 2,
        "inputs_flagged_with_masking": 0,
        "inputs_flagged_without_masking": 6,
        "inputs_graded": 80,
    }
    assert summary["interval_width"] == {
        "10": {"class": 0.4, "case": 0.2},
        "20": {"class": None, "case": None},
    }
    assert summary["reproducers"] == {
        "count": 2,
        "variants": 2,
        "median_original_size": 40.0,
        "median_size": 6.0,
        "max_size": 8,
        "one_minimal": 2,
        "median_tests": 40.0,
    }
    assert summary["time"]["program_runs"] == 4 * (40 + 4) + 4 * 20 * 4
    assert summary["time"]["runs_per_second"] == 62.0
    assert summary["programs"][0]["novelty"] == {
        "detected": 1.5,
        "classes": 6.0,
        "equivalents_flagged": 0,
    }
