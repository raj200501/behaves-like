"""Awkward programs end to end: nothing here may crash the tool or produce a wrong verdict."""

from __future__ import annotations

import copy
import json
import random
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from behaves_like import api
from behaves_like.cli import main
from behaves_like.fingerprint import fingerprint
from behaves_like.model import Case, Observation, RunConfig
from behaves_like.report import render
from behaves_like.suite import Suite
from conftest import GENEROUS, script

RUN = RunConfig(timeout=GENEROUS)

# The word printed depends on how often the program has run: no typed mask explains that.
FLAKY = """
import os, sys
path = os.path.join(os.environ["COUNTER_DIR"], "runs")
runs = int(open(path).read()) if os.path.exists(path) else 0
with open(path, "w") as handle:
    handle.write(str(runs + 1))
sys.stdin.read()
print(["alpha", "beta", "gamma", "delta"][runs % 4])
"""

BINARY = """
import sys
data = sys.stdin.buffer.read()
sys.stdout.buffer.write(bytes(range(256)) + data[::-1] + b"\\xff\\xfe\\x00tail")
sys.stderr.buffer.write(b"\\x80warn \\x01\\x1b[0m\\n")
"""
BINARY_OTHER = BINARY.replace(
    'b"\\xff\\xfe\\x00tail"',
    '(b"\\xff\\xfe\\x00tail" if b"q" not in data else b"\\xff\\xfe\\x01tail")',
)


def seeds_in(tmp_path: Path, *contents: bytes) -> Path:
    seeds = tmp_path / "seeds"
    seeds.mkdir()
    for number, content in enumerate(contents, start=1):
        (seeds / f"{number}.txt").write_bytes(content)
    return seeds


def flaky_reference(tmp_path: Path) -> tuple[str, RunConfig]:
    counters = tmp_path / "counters"
    counters.mkdir()
    run = RunConfig(timeout=GENEROUS, env=(("COUNTER_DIR", str(counters)),))
    return script(tmp_path, "flaky.py", FLAKY), run


def test_a_reference_that_is_flaky_everywhere_gives_no_verdict(tmp_path: Path) -> None:
    reference, run = flaky_reference(tmp_path)
    seeds = seeds_in(tmp_path, b"one\n", b"two\n")
    report = api.compare(
        reference, reference, seeds=seeds, only_seeds=True, use_help=False, run=run, clock_wait=0
    )
    assert len(report.results) == 2 and not report.scored
    assert not report.graded and not report.agrees
    text = render(report, "text")
    assert "result: NOT GRADED" in text and "AGREES" not in text
    assert "flaky inputs (excluded from the score): 2" in text
    data = json.loads(render(report, "json"))
    assert data["agrees"] is False and data["graded"] is False and len(data["flaky"]) == 2
    junit = ET.fromstring(render(report, "junit"))
    assert junit.get("errors") == "1" and junit.find("testcase/error") is not None


def test_no_verdict_is_exit_status_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reference, run = flaky_reference(tmp_path)
    spec = tmp_path / "spec.toml"
    counters = dict(run.env)["COUNTER_DIR"]
    spec.write_text(f'version = 1\nhelp = false\n[env]\nCOUNTER_DIR = "{counters}"\n')
    seeds = seeds_in(tmp_path, b"one\n")
    argv = ["compare", "--reference", reference, "--candidate", reference, "--spec", str(spec)]
    status = main([*argv, "--seeds", str(seeds), "--only-seeds", "--no-out", "--clock-wait", "0"])
    captured = capsys.readouterr()
    assert status == 2 and "NOT GRADED" in captured.out
    assert "no input could be scored" in captured.err


def test_some_flaky_inputs_are_listed_and_the_rest_is_graded(tmp_path: Path) -> None:
    source = FLAKY.replace("runs % 4", "runs % 4 if 'flaky' in data else 0").replace(
        "sys.stdin.read()", "data = sys.stdin.read()"
    )
    counters = tmp_path / "counters"
    counters.mkdir()
    run = RunConfig(timeout=GENEROUS, env=(("COUNTER_DIR", str(counters)),))
    reference = script(tmp_path, "partly.py", source)
    seeds = seeds_in(tmp_path, b"steady\n", b"flaky\n")
    report = api.compare(
        reference, reference, seeds=seeds, only_seeds=True, use_help=False, run=run, clock_wait=0
    )
    assert report.graded and report.agrees and len(report.scored) == 1
    text = render(report, "text")
    assert "flaky inputs (excluded from the score): 1" in text
    assert 'stdin="flaky\\n"' in text and "no typed mask explains" in text


def test_fingerprints_are_printable_whatever_the_program_prints() -> None:
    noisy = Observation(
        exit_code=1, stdout=b"\x00\xff", stderr=b"\x80bad \x01\x1b[31m \xc3\xa9 \xed\xa0\x80\n"
    )
    label = fingerprint(Case(), noisy)
    assert label.isprintable() and "bad" in label
    label.encode("utf-8")  # no lone surrogates


def test_binary_output_survives_the_whole_pipeline(tmp_path: Path) -> None:
    reference = script(tmp_path, "binary.py", BINARY)
    other = script(tmp_path, "binary_other.py", BINARY_OTHER)
    seeds = seeds_in(tmp_path, b"plain\n", b"\xff\x00q\x01 tail\n", b"")
    suite = api.explore(reference, seeds=seeds, only_seeds=True, use_help=False, run=RUN)
    assert not any(case.flaky for case in suite.cases)
    stored = Suite.from_json(json.loads(json.dumps(suite.to_json())))
    assert [c.expected for c in stored.cases] == [c.expected for c in suite.cases]
    assert stored.cases[1].expected.stdout.endswith(b"\x01q\x00\xff\xff\xfe\x00tail")
    assert api.grade(stored, reference, reference=reference).agrees
    report = api.grade(stored, other, reference=reference)
    assert not report.agrees and len(report.findings) == 1
    assert report.findings[0].case == Case(stdin=b"q") and report.findings[0].one_minimal
    for fmt in ("text", "json", "junit"):
        rendered = render(report, fmt)
        rendered.encode("utf-8")
        assert rendered.isprintable() or all(ch.isprintable() or ch in "\n\t" for ch in rendered)
    ET.fromstring(render(report, "junit"))
    regression = Suite.from_json(json.loads(json.dumps(report.regression_suite().to_json())))
    assert not api.replay(regression, other).agrees and api.replay(regression, reference).agrees


def test_output_beyond_the_cap_is_compared_up_to_the_cap(tmp_path: Path) -> None:
    big = 'import sys\nsys.stdin.read()\nsys.stdout.write(%s"line\\n" * 60000 + "%s\\n")\n'
    reference = script(tmp_path, "big.py", big % ("", "end"))
    longer = script(tmp_path, "longer.py", big % ("", "END"))
    early = script(tmp_path, "early.py", big % ('"LINE\\n" + ', "end"))
    seeds = seeds_in(tmp_path, b"x\n")
    capped = RunConfig(timeout=10.0, max_output=50_000)
    suite = api.explore(reference, seeds=seeds, only_seeds=True, use_help=False, run=capped)
    expected = suite.cases[0].expected
    assert expected.status == "output-limit" and len(expected.stdout) == 50_000
    assert len(json.dumps(suite.to_json())) < 200_000  # the stored output is the capped one
    # a difference beyond the cap is not seen (a documented limit); one before it is
    assert api.grade(suite, longer, reference=reference).agrees
    report = api.grade(suite, early, reference=reference)
    assert not report.agrees and report.findings[0].signature == "stdout:case"
    whole = api.explore(reference, seeds=seeds, only_seeds=True, use_help=False, run=RUN)
    assert whole.cases[0].expected.status == "exit:0"
    assert not api.grade(whole, longer, reference=reference).agrees


def test_a_candidate_that_hangs_is_a_divergence_with_a_small_reproducer(tmp_path: Path) -> None:
    echo = "import sys, time\ndata = sys.stdin.read()\nsys.stdout.write(data.upper())\n"
    hangs = echo.replace("sys.stdout", "if 'z' in data:\n    time.sleep(60)\nsys.stdout")
    reference = script(tmp_path, "echo.py", echo)
    candidate = script(tmp_path, "hangs.py", hangs)
    seeds = seeds_in(tmp_path, b"ab\n", b"a z b\n")

    def check(limit: float) -> None:
        run = RunConfig(timeout=limit)
        suite = api.explore(reference, seeds=seeds, only_seeds=True, use_help=False, run=run)
        report = api.grade(suite, candidate, reference=reference, per_signature=1)
        assert not report.agrees and report.score.cases.agree == 1
        finding = report.findings[0]
        assert finding.signature.startswith("status:exit:0->timeout")
        assert finding.case == Case(stdin=b"z") and finding.one_minimal
        assert finding.actual.status == "timeout"

    # The limit also applies to the runs that are meant to finish, and every run that hangs
    # costs the whole limit, so it is short: 0.4 s for a program that takes a few hundredths
    # of a second.  On a machine too busy for that at this moment a run that should finish
    # is cut off and the result is another one.  The check is then repeated with four and
    # sixteen times the limit; a real defect fails all three, and only that fails the test.
    failure = None
    for limit in (0.4, 1.6, 6.4):
        try:
            check(limit)
            return
        except AssertionError as error:
            failure = error
    assert failure is not None
    raise failure


SPELLINGS = """
import sys
args = sys.argv[1:]
loud = bool(args) and args[0] in ("-u", "--upper")
data = sys.stdin.read()
sys.stdout.write(data.upper() if loud else data)
"""


def test_one_defect_reached_through_two_spellings_is_listed_twice_and_the_report_says_why(
    tmp_path: Path,
) -> None:
    reference = script(tmp_path, "spell.py", SPELLINGS)
    candidate = script(
        tmp_path, "spell_bug.py", SPELLINGS.replace("data.upper() if loud else ", "")
    )
    seeds = tmp_path / "seeds"
    seeds.mkdir()
    (seeds / "1.case.json").write_text('{"args": ["-u"], "stdin": "ab\\n"}')
    (seeds / "2.case.json").write_text('{"args": ["--upper"], "stdin": "ab\\n"}')
    suite = api.explore(reference, seeds=seeds, only_seeds=True, use_help=False, run=RUN)
    report = api.grade(suite, candidate, reference=reference)
    assert [f.signature for f in report.findings] == ["stdout:case", "stdout:case"]
    assert {f.case.args for f in report.findings} == {("-u",), ("--upper",)}
    text = " ".join(render(report, "text").split())
    assert "divergences: 2 distinct" in text
    assert "stay separate because their minimized inputs differ" in text
    one = api.grade(suite, candidate, reference=reference, per_signature=1)
    assert len(one.findings) == 1
    assert "stay separate" not in render(one, "text")


def test_a_candidate_whose_output_varies_is_reported_as_such(tmp_path: Path) -> None:
    reference = script(tmp_path, "steady.py", "import sys\nsys.stdin.read()\nprint('alpha')\n")
    candidate, run = flaky_reference(tmp_path)
    seeds = seeds_in(tmp_path, b"one\n")
    suite = api.explore(reference, seeds=seeds, only_seeds=True, use_help=False, run=run)
    (tmp_path / "counters" / "runs").write_text("1")  # the candidate's next word is "beta"
    report = api.grade(suite, candidate, reference=reference)
    assert not report.agrees and report.score.cases.agree == 0
    text = render(report, "text")
    if report.findings:  # the minimization runs happened to disagree again
        assert report.not_reproduced == 0
    else:
        assert report.not_reproduced == 1
        assert "did not diverge again" in text and "result: DIVERGES" in text
        assert json.loads(render(report, "json"))["not_reproduced"] == 1


COUNTING = """
import os, sys
with open(os.path.join(os.environ["COUNT_DIR"], sys.argv[1]), "a") as handle:
    handle.write("x")
data = sys.stdin.read()
wrong = sys.argv[1] == "candidate" and "q" in data
sys.stdout.write(data.lower() if wrong else data.upper())
"""


def test_reported_run_counts_are_the_runs_that_happened(tmp_path: Path) -> None:
    counts = tmp_path / "counts"
    counts.mkdir()
    program = script(tmp_path, "counting.py", COUNTING)
    run = RunConfig(timeout=GENEROUS, env=(("COUNT_DIR", str(counts)),))
    seeds = seeds_in(tmp_path, b"hello\n", b"a q b\n", b"quit now\n")
    reference, candidate = f"{program} reference", f"{program} candidate"
    report = api.compare(
        reference, candidate, seeds=seeds, only_seeds=True, use_help=False, run=run, clock_wait=0
    )
    assert not report.agrees and [f.case for f in report.findings] == [Case(stdin=b"q")]
    assert report.reference_runs == len((counts / "reference").read_text())
    assert report.candidate_runs == len((counts / "candidate").read_text())
    assert report.candidate_runs > 3 and report.confirmation_runs == 0
    shrinking = report.reference_runs - report.suite.reference_runs + report.candidate_runs - 3
    assert report.minimization_runs == shrinking > 0
    assert json.loads(render(report, "json"))["runs"] == {
        "reference": report.reference_runs,
        "candidate": report.candidate_runs,
        "confirmation": 0,
        "minimization": report.minimization_runs,
    }


def _places(node: object, prefix: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
    """Every position in a JSON document, as the keys and indexes that lead to it."""
    found = [prefix] if prefix else []
    if isinstance(node, dict):
        for key, value in node.items():
            found += _places(value, (*prefix, key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found += _places(value, (*prefix, index))
    return found


def test_a_damaged_suite_is_rejected_when_loaded_or_can_be_graded(tmp_path: Path) -> None:
    """Whatever a hand-edited suite holds, the error names the suite; grading never crashes."""
    command = script(tmp_path, "upper.py", "import sys; print(sys.stdin.read().upper(), end='')")
    seeds = seeds_in(tmp_path, b"one\ntwo\n", b"")
    suite = api.explore(command, seeds=seeds, only_seeds=True, use_help=False, run=RUN)
    document = suite.to_json()
    mask = {"kind": "number", "stream": "stdout", "pattern": r"(?P<v0>\d+) lines", "evidence": []}
    document["classes"][0]["masks"] = [mask]
    assert Suite.from_json(document).all_masks()
    places = _places(document)
    values = [None, 0, -1, 2.5, "", "x", "(", [], {}, [1], {"a": 1}, True, ["a", 2], 10**30]
    rng = random.Random(7)
    rejected = graded = 0
    for _ in range(150):
        damaged = copy.deepcopy(document)
        *path, last = rng.choice(places)
        node = damaged
        for key in path:
            node = node[key]
        if isinstance(node, dict) and rng.random() < 0.2:
            del node[last]
        else:
            node[last] = rng.choice(values)
        try:
            loaded = Suite.from_json(damaged)
        except ValueError:
            rejected += 1
            continue
        report = api.grade(loaded, command, minimize=False)
        assert render(report, "text") and render(report, "junit")
        json.loads(render(report, "json"))
        graded += 1
    assert rejected > 20 and graded > 20


def test_a_value_that_never_varied_on_the_reference_is_compared_exactly(tmp_path: Path) -> None:
    """Nothing is masked without evidence, even where a person would guess a duration."""
    reference = script(tmp_path, "steady.py", "print('sorted 2 lines in 0.023 ms')")
    slower = script(tmp_path, "slower.py", "print('sorted 2 lines in 0.030 ms')")
    seeds = seeds_in(tmp_path, b"a\n")
    report = api.compare(reference, slower, seeds=seeds, only_seeds=True, use_help=False, run=RUN)
    assert not report.suite.all_masks() and not report.agrees
    assert [finding.signature for finding in report.findings] == ["stdout:content"]
