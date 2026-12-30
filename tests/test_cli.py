"""End-to-end tests of the command line: exit status, report formats, saved suites."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from behaves_like import __version__
from behaves_like.cli import build_parser, main

FAST = ["--clock-wait", "0", "--timeout", "30"]  # see GENEROUS in conftest.py


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main([str(arg) for arg in argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_every_argument_of_every_command_has_help_text() -> None:
    parser = build_parser()
    actions = parser._subparsers._group_actions  # type: ignore[union-attr]
    commands = next(a for a in actions if isinstance(a, argparse._SubParsersAction)).choices
    assert list(commands) == ["compare", "explore", "replay", "minimize", "bench"]
    for name, command in commands.items():
        for action in command._actions:
            assert action.help, f"{name}: {action.option_strings or action.dest} has no help"


def test_version_and_module_entry_point() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "behaves_like", "--version"], capture_output=True, text=True
    )
    assert result.returncode == 0 and result.stdout.strip() == f"behaves-like {__version__}"


def test_compare_equivalent_exits_zero(
    capsys: pytest.CaptureFixture[str], reference_cmd: str, equivalent_cmd: str, tmp_path: Path
) -> None:
    code, out, err = run(
        capsys,
        *("compare", "--reference", reference_cmd, "--candidate", equivalent_cmd),
        *("--budget", "30", "--out", tmp_path / "out", *FAST),
    )
    assert code == 0
    assert "result: AGREES on every behavior class exercised" in out
    assert "no disagreement seen" in out and "95% bound" in out
    assert "masks learned from reference runs: none" in out
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == [
        "report.json",
        "report.txt",
        "suite.json",
    ]
    assert "wrote suite.json, report.txt, report.json" in err


def test_compare_divergent_exits_one_and_minimizes(
    capsys: pytest.CaptureFixture[str],
    reference_cmd: str,
    divergent_cmd: str,
    seeds_dir: Path,
    tmp_path: Path,
) -> None:
    out_dir = tmp_path / "out"
    code, out, _ = run(
        capsys,
        *("compare", "--reference", reference_cmd, "--candidate", divergent_cmd),
        *("--seeds", seeds_dir, "--budget", "80", "--out", out_dir, *FAST),
    )
    assert code == 1
    assert "result: DIVERGES" in out and "[1] stdout:content" in out
    report = json.loads((out_dir / "report.json").read_text())
    assert report["schema"] == "behaves-like/report/1" and report["agrees"] is False
    assert report["score"]["classes"]["agree"] < report["score"]["classes"]["total"]
    reproducer = report["findings"][0]["reproducer"]
    # one-minimal: both flags and two lines of input (two characters, on stdin or in the
    # one file operand) are needed to show the difference, and nothing else is left
    assert {"-n", "-r"} <= set(reproducer["args"]) and len(reproducer["args"]) <= 3
    content = reproducer.get("stdin", "") + "".join(reproducer.get("files", {}).values())
    assert len(content) == 2 and "\n" in content, reproducer
    assert report["findings"][0]["one_minimal"] is True

    # the regression suite replays without the generator and without the reference
    regression = out_dir / "regression.suite.json"
    code, out, _ = run(capsys, "replay", regression, "--candidate", divergent_cmd)
    assert code == 1 and "result: DIVERGES" in out
    code, out, _ = run(capsys, "replay", regression, "--candidate", reference_cmd)
    assert code == 0 and "result: AGREES" in out


def test_json_and_junit_formats(
    capsys: pytest.CaptureFixture[str], reference_cmd: str, divergent_cmd: str, seeds_dir: Path
) -> None:
    base = ("compare", "--reference", reference_cmd, "--candidate", divergent_cmd)
    options = ("--seeds", seeds_dir, "--budget", "60", "--no-out", *FAST)
    code, out, _ = run(capsys, *base, *options, "--format", "json")
    report = json.loads(out)
    assert code == 1
    assert set(report) >= {
        *("schema", "tool_version", "reference", "candidate", "agrees", "config", "score"),
        *("strength", "classes", "masks", "flaky", "findings", "notes", "runs"),
    }
    assert report["strength"]["inputs"] == 60
    assert sum(report["strength"]["saturation"]["new_classes"]) == report["strength"]["classes"]
    for proportion in (report["score"]["classes"], report["score"]["cases"]):
        assert 0 <= proportion["low"] <= proportion["score"] <= proportion["high"] <= 1

    code, out, _ = run(capsys, *base, *options, "--format", "junit")
    root = ET.fromstring(out)
    assert code == 1 and root.tag == "testsuite"
    assert int(root.attrib["tests"]) == len(root.findall("testcase")) == len(report["classes"])
    failed = [case for case in root.findall("testcase") if case.find("failure") is not None]
    assert int(root.attrib["failures"]) == len(failed) > 0
    assert len(failed) == report["score"]["classes"]["total"] - report["score"]["classes"]["agree"]


def test_explore_then_replay(
    capsys: pytest.CaptureFixture[str],
    reference_cmd: str,
    equivalent_cmd: str,
    divergent_cmd: str,
    seeds_dir: Path,
    tmp_path: Path,
) -> None:
    suite = tmp_path / "suite.json"
    code, out, _ = run(
        capsys,
        *("explore", "--reference", reference_cmd, "--seeds", seeds_dir),
        *("--budget", "60", "-o", suite, *FAST),
    )
    assert code == 0 and "inputs: 60 (0 flaky)" in out and f"wrote {suite}" in out
    assert "grammar: help: 3 flag(s), 1 positional(s)" in out
    saved = json.loads(suite.read_text())
    assert saved["schema"] == "behaves-like/suite/1" and len(saved["cases"]) == 60

    code, out, _ = run(capsys, "replay", suite, "--candidate", equivalent_cmd, "--jobs", "3")
    assert code == 0 and "result: AGREES" in out
    code, out, _ = run(capsys, "replay", suite, "--candidate", divergent_cmd)
    assert code == 1 and "not minimized" in out  # no reference given: inputs reported as found
    code, out, _ = run(
        capsys, "replay", suite, "--candidate", divergent_cmd, "--reference", reference_cmd
    )
    assert code == 1 and "one-minimal" in out


def test_minimize_command(
    capsys: pytest.CaptureFixture[str], reference_cmd: str, divergent_cmd: str, tmp_path: Path
) -> None:
    case = tmp_path / "case.json"
    case.write_text(json.dumps({"args": ["-r", "--sep", ":", "-n"], "stdin": "one\ntwo\nthree\n"}))
    shrunk = tmp_path / "min.json"
    code, out, _ = run(
        capsys,
        *("minimize", case, "--reference", reference_cmd, "--candidate", divergent_cmd),
        *("-o", shrunk, "--timeout", "30"),
    )
    assert code == 1 and "stdout:content" in out
    minimal = json.loads(shrunk.read_text())
    assert sorted(minimal["args"]) == ["-n", "-r"]
    assert len(minimal["stdin"]) == 2 and "\n" in minimal["stdin"]
    code, out, _ = run(
        capsys, "minimize", case, "--reference", reference_cmd, "--candidate", reference_cmd
    )
    assert code == 0 and "agrees" in out


def test_stderr_modes(
    capsys: pytest.CaptureFixture[str], reference_cmd: str, tmp_path: Path, seeds_dir: Path
) -> None:
    source = Path(reference_cmd.split()[-1]).read_text()
    reworded = tmp_path / "reworded.py"
    reworded.write_text(source.replace("shout: unknown option", "shout: bad option"))
    base = (
        *("compare", "--reference", reference_cmd, "--candidate", f"{sys.executable} {reworded}"),
        *("--seeds", seeds_dir, "--budget", "80", "--no-out", *FAST),
    )
    code, out, _ = run(capsys, *base)
    assert code == 1 and "stderr:content" in out
    code, _, _ = run(capsys, *base, "--stderr", "presence")
    assert code == 0
    code, _, _ = run(capsys, *base, "--stderr", "ignore")
    assert code == 0


@pytest.mark.parametrize(
    "argv",
    [
        ["compare", "--reference", "true"],
        ["compare", "--reference", "true", "--candidate", "true", "--budget", "5", "--time", "1"],
        ["replay"],
        ["frobnicate"],
        [],
    ],
)
def test_usage_errors_exit_two(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(argv)
    assert caught.value.code == 2


def test_bad_files_exit_two(
    capsys: pytest.CaptureFixture[str], reference_cmd: str, tmp_path: Path
) -> None:
    bad_spec = tmp_path / "spec.toml"
    bad_spec.write_text("version = 99\n")
    code, _, err = run(
        capsys,
        *("compare", "--reference", reference_cmd, "--candidate", reference_cmd),
        *("--spec", bad_spec, "--no-out"),
    )
    assert code == 2 and "version must be 1" in err
    code, _, err = run(capsys, "replay", tmp_path / "missing.json", "--candidate", reference_cmd)
    assert code == 2 and "missing.json" in err
    not_a_suite = tmp_path / "other.json"
    not_a_suite.write_text('{"schema": "something/else"}')
    code, _, err = run(capsys, "replay", not_a_suite, "--candidate", reference_cmd)
    assert code == 2 and "schema" in err
    not_json = tmp_path / "case.json"
    not_json.write_text("{not json")
    code, _, err = run(
        capsys, "minimize", not_json, "--reference", reference_cmd, "--candidate", reference_cmd
    )
    assert code == 2 and "case.json: not valid JSON" in err
    code, out, err = run(
        capsys,
        *("compare", "--reference", reference_cmd, "--candidate", reference_cmd),
        *("--out", not_json, "--budget", "5"),
    )
    assert (code, out) == (2, "") and "output directory expected" in err


def test_candidate_that_cannot_be_run_is_a_divergence_not_a_crash(
    capsys: pytest.CaptureFixture[str], reference_cmd: str
) -> None:
    code, out, _ = run(
        capsys,
        *("compare", "--reference", reference_cmd, "--candidate", "no-such-program-xyz"),
        *("--budget", "10", "--no-out", "--no-minimize", *FAST),
    )
    assert code == 1 and "exit:127" in out


def test_a_reference_that_cannot_be_run_is_an_error_not_a_score(
    capsys: pytest.CaptureFixture[str], reference_cmd: str, tmp_path: Path
) -> None:
    missing = "no-such-program-xyz --flag"
    code, out, err = run(
        capsys, "compare", "--reference", missing, "--candidate", missing, "--no-out"
    )
    assert (code, out) == (2, "")
    assert "reference command cannot be executed: no-such-program-xyz" in err
    suite = tmp_path / "suite.json"
    code, _, err = run(capsys, "explore", "--reference", missing, "-o", suite)
    assert code == 2 and "cannot be executed" in err and not suite.exists()
    # a file that exists but is not executable is the same mistake
    plain = tmp_path / "tool.py"
    plain.write_text("print('hello')\n")
    code, _, err = run(capsys, "explore", "--reference", str(plain), "-o", suite)
    assert code == 2 and "cannot be executed" in err and not suite.exists()

    case = tmp_path / "case.json"
    case.write_text('{"args": []}')
    code, _, err = run(
        capsys, "minimize", case, "--reference", missing, "--candidate", reference_cmd
    )
    assert code == 2 and "cannot be executed" in err
    code, out, _ = run(
        capsys,
        *("explore", "--reference", reference_cmd, "--budget", "5", "-o", suite, *FAST),
    )
    assert code == 0
    code, _, err = run(
        capsys, "replay", suite, "--candidate", reference_cmd, "--reference", missing
    )
    assert code == 2 and "cannot be executed" in err


@pytest.mark.parametrize(
    "option",
    [
        ["--budget", "0"],
        ["--budget", "-3"],
        ["--time", "0"],
        ["--timeout", "0"],
        ["--timeout", "nan"],
        ["--max-output", "0"],
        ["--jobs", "0"],
        ["--clock-wait", "-1"],
    ],
)
def test_limits_must_be_positive(option: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["compare", "--reference", "true", "--candidate", "true", *option])
    assert caught.value.code == 2
    assert option[0] in capsys.readouterr().err


def test_a_suite_without_inputs_is_not_graded(
    capsys: pytest.CaptureFixture[str], reference_cmd: str
) -> None:
    base = ("compare", "--reference", reference_cmd, "--candidate", reference_cmd)
    code, out, err = run(capsys, *base, "--only-seeds", "--no-out")
    assert code == 2
    assert "result: NOT GRADED, there are no inputs" in out
    assert "0/0" not in out and "1.000" not in out and "score: none" in out
    assert "there are no inputs" in err
    code, out, _ = run(capsys, *base, "--only-seeds", "--no-out", "--format", "json")
    report = json.loads(out)
    assert code == 2 and report["graded"] is False and report["agrees"] is False
    assert report["score"]["classes"] == {
        "agree": 0,
        "total": 0,
        "score": None,
        "low": None,
        "high": None,
    }
    code, out, _ = run(capsys, *base, "--only-seeds", "--no-out", "--format", "junit")
    root = ET.fromstring(out)
    assert code == 2 and root.attrib["errors"] == "1"
    assert [p.attrib["name"] for p in root.iter("property")] == ["reference", "candidate"]


def test_the_same_seed_gives_the_same_report(
    capsys: pytest.CaptureFixture[str], reference_cmd: str, divergent_cmd: str, seeds_dir: Path
) -> None:
    base = ("compare", "--reference", reference_cmd, "--candidate", divergent_cmd)
    options = ("--seeds", seeds_dir, "--budget", "50", "--no-out", "--format", "json", *FAST)
    reports = []
    for seed in ("7", "7", "8"):
        code, out, _ = run(capsys, *base, *options, "--seed", seed)
        report = json.loads(out)
        assert code == 1 and report.pop("elapsed_seconds") >= 0
        reports.append(report)
    assert reports[0] == reports[1]
    assert reports[0]["config"]["seed"] == 7 and reports[2]["config"]["seed"] == 8
    assert reports[0]["classes"] != reports[2]["classes"]


def test_the_report_does_not_depend_on_the_number_of_jobs(
    capsys: pytest.CaptureFixture[str], reference_cmd: str, divergent_cmd: str, seeds_dir: Path
) -> None:
    base = ("compare", "--reference", reference_cmd, "--candidate", divergent_cmd)
    options = ("--seeds", seeds_dir, "--budget", "50", "--no-out", "--format", "json", *FAST)
    reports = []
    for jobs in ("1", "4"):
        code, out, _ = run(capsys, *base, *options, "--jobs", jobs)
        report = json.loads(out)
        assert code == 1 and report.pop("elapsed_seconds") >= 0
        reports.append(report)
    assert reports[0]["findings"] and reports[0] == reports[1]


def test_a_time_budget_is_recorded_as_one(
    capsys: pytest.CaptureFixture[str], reference_cmd: str, tmp_path: Path
) -> None:
    suite_path = tmp_path / "suite.json"
    # A limit of a nanosecond has passed before a second input is drawn, and the first input
    # always runs: exactly one input on any machine, with no stopwatch in the test.
    brief = "0.000000001"
    code, _, _ = run(
        capsys, "explore", "--reference", reference_cmd, "--time", brief, "-o", suite_path, *FAST
    )
    suite = json.loads(suite_path.read_text())
    assert code == 0 and len(suite["cases"]) == 1
    assert suite["config"]["time_limit"] == 1e-9 and suite["config"]["budget"] is None

    base = ("compare", "--reference", reference_cmd, "--candidate", reference_cmd)
    code, out, _ = run(capsys, *base, "--time", brief, "--no-out", "--format", "json", *FAST)
    report = json.loads(out)
    assert code == 0 and report["agrees"] is True
    assert report["config"]["time_limit"] == 1e-9 and report["config"]["budget"] is None
    assert report["strength"]["inputs"] == 1

    code, out, _ = run(capsys, *base, "--budget", "12", "--no-out", "--format", "json", *FAST)
    config = json.loads(out)["config"]
    assert config["budget"] == 12 and "time_limit" not in config


def test_the_random_strategy_is_selectable_and_recorded(
    capsys: pytest.CaptureFixture[str], reference_cmd: str, divergent_cmd: str, seeds_dir: Path
) -> None:
    base = ("compare", "--reference", reference_cmd, "--candidate", divergent_cmd)
    options = ("--seeds", seeds_dir, "--budget", "80", "--no-out", "--format", "json", *FAST)
    code, out, _ = run(capsys, *base, *options, "--strategy", "random")
    report = json.loads(out)
    assert code == 1 and report["config"]["strategy"] == "random"
    assert report["strength"]["inputs"] == 80 and report["findings"]


PID_PROGRAM = """
import os, sys
sys.stdout.write(f"worker {os.getpid()}\\n" + sys.stdin.read().upper())
"""


def test_no_mask_compares_raw_output(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """A reference that prints its process id: equal to itself under the learned mask only."""
    program = tmp_path / "pid.py"
    program.write_text(PID_PROGRAM)
    command = f"{sys.executable} {program}"
    seeds = tmp_path / "seeds"
    seeds.mkdir()
    (seeds / "a.txt").write_text("one\ntwo\n")
    base = ("compare", "--reference", command, "--candidate", command, "--seeds", seeds)
    options = ("--only-seeds", "--no-help", "--no-out", *FAST)
    code, out, _ = run(capsys, *base, *options)
    assert code == 0 and "result: AGREES" in out
    assert "number in stdout: 'worker <number>'" in out
    code, out, _ = run(capsys, *base, *options, "--no-mask")
    assert code == 1 and "result: DIVERGES" in out and "[1] stdout:content" in out


def test_a_single_class_is_not_called_classes(
    capsys: pytest.CaptureFixture[str], reference_cmd: str, tmp_path: Path
) -> None:
    seeds = tmp_path / "seeds"
    seeds.mkdir()
    (seeds / "a.txt").write_text("one\n")
    base = ("compare", "--reference", reference_cmd, "--candidate", reference_cmd)
    code, out, _ = run(
        capsys, *base, "--seeds", seeds, "--only-seeds", "--no-help", "--no-out", *FAST
    )
    assert code == 0 and "behavior classes: 1\n" in out
    sentence = "with 1 class that is compatible with up to 95.0% of classes disagreeing"
    assert sentence in " ".join(out.split())  # the sentence is wrapped in the report
    code, out, _ = run(capsys, *base, "--budget", "12", "--no-out", *FAST)
    assert code == 0 and " classes that is compatible with up to " in " ".join(out.split())
    # the tool's own sentences are wrapped; the two command lines are data and stay whole
    sentences = [x for x in out.splitlines() if not x.startswith(("reference:", "candidate:"))]
    assert all(len(line) <= 88 for line in sentences)


SUITE_SCHEMA = "behaves-like/suite/1"
STORED_CASE = {
    "id": "c1",
    "class": "k9",
    "input": {"args": []},
    "expected": {"exit_code": 0, "stdout": "", "stderr": "", "files": []},
}
# a class whose mask holds a pattern that is not a regular expression
BAD_MASK = {
    "id": "k9",
    "fingerprint": "exit:0",
    "masks": [{"kind": "number", "stream": "stdout", "pattern": "("}],
}


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ({"schema": SUITE_SCHEMA, "cases": [{"id": "c1"}]}, "missing key 'input'"),
        ({"schema": SUITE_SCHEMA, "cases": "x"}, "malformed suite"),
        ({"schema": SUITE_SCHEMA, "cases": [STORED_CASE], "classes": []}, "class k9"),
        ({"schema": SUITE_SCHEMA, "cases": [{**STORED_CASE, "input": {"args": "a"}}]}, "args"),
        ({"schema": "something/else", "cases": []}, "not a behaves-like suite"),
        ({"schema": SUITE_SCHEMA, "cases": [STORED_CASE], "classes": [BAD_MASK]}, "malformed"),
        ({"schema": SUITE_SCHEMA, "cases": [], "config": {"run": 5}}, "malformed suite"),
        ({"schema": SUITE_SCHEMA, "cases": [], "config": {"run": {"timeout": []}}}, "malformed"),
        ({"schema": SUITE_SCHEMA, "cases": [], "config": {"run": {"env": "x"}}}, "malformed"),
        ({"schema": SUITE_SCHEMA, "cases": [], "config": {"clock_wait": "soon"}}, "malformed"),
        ([1, 2], "not a behaves-like suite"),
    ],
)
def test_a_malformed_suite_is_an_error_not_a_divergence(
    document: object, message: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "suite.json"
    path.write_text(json.dumps(document))
    code, out, err = run(capsys, "replay", path, "--candidate", f"{sys.executable} -c pass")
    assert code == 2 and not out
    assert message in err and str(path) in err and "Traceback" not in err


def test_a_malformed_case_file_names_the_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "case.json"
    path.write_text('{"args": ["a"], "stdin": 5}')
    command = f"{sys.executable} -c pass"
    code, _, err = run(capsys, "minimize", path, "--reference", command, "--candidate", command)
    assert code == 2 and f"{path}: not a valid case" in err and "Traceback" not in err


def test_an_unexpected_exception_is_exit_status_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def broken(*args: object, **options: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr("behaves_like.api.explore", broken)
    code, out, err = run(
        capsys, "explore", "--reference", f"{sys.executable} -c pass", "-o", tmp_path / "s.json"
    )
    assert code == 2 and not out  # status 1 is reserved for "the candidate diverges"
    assert "internal error" in err and "RuntimeError: boom" in err
