"""Confirmation runs: a divergence that a mask could explain is re-measured on the reference."""

from __future__ import annotations

from pathlib import Path

from behaves_like import api
from behaves_like.masking import only_values_differ, runs_for_line_order
from behaves_like.model import Observation, RunConfig
from behaves_like.suite import Suite
from conftest import GENEROUS, script

# The elapsed time repeats in the first two runs of an input (the two runs of exploration)
# and differs from the third run on; the line count never varies.
REFERENCE = """
import os, sys
data = sys.stdin.read()
path = os.path.join(os.environ["COUNTER_DIR"], data.strip() or "empty")
runs = int(open(path).read()) if os.path.exists(path) else 0
with open(path, "w") as handle:
    handle.write(str(runs + 1))
print("read", data.count("\\n"), "lines")
print("took", 5 if runs < 2 else 5 + runs, "ms")
"""
SAME_BEHAVIOR = """
import sys
data = sys.stdin.read()
print("read", data.count("\\n"), "lines")
print("took", 9, "ms")
"""
WRONG_COUNT = SAME_BEHAVIOR.replace('data.count("\\n")', 'data.count("\\n") + 1')
WRONG_WORD = SAME_BEHAVIOR.replace('"ms"', '"msec"')


def explored(tmp_path: Path) -> tuple[str, Suite]:
    counters = tmp_path / "counters"
    counters.mkdir()
    seeds = tmp_path / "seeds"
    seeds.mkdir()
    (seeds / "1.txt").write_text("one\ntwo\n")
    reference = script(tmp_path, "reference.py", REFERENCE)
    run = RunConfig(timeout=GENEROUS, env=(("COUNTER_DIR", str(counters)),))
    suite = api.explore(
        reference, seeds=seeds, only_seeds=True, use_help=False, run=run, clock_wait=0.0
    )
    assert not suite.all_masks() and suite.reference_runs == 2  # the two runs agreed
    return reference, suite


def test_a_value_only_divergence_is_confirmed_before_it_counts(tmp_path: Path) -> None:
    reference, suite = explored(tmp_path)
    candidate = script(tmp_path, "same.py", SAME_BEHAVIOR)
    assert not api.grade(suite, candidate).agrees  # without the reference: reported as is
    report = api.grade(suite, candidate, reference=reference)
    assert report.agrees and report.score.cases.agree == 1 and not report.findings
    assert [mask.shape for _, mask in report.suite.all_masks()] == ["took <number> ms"]
    assert report.reference_runs == suite.reference_runs + 1  # the third run settled it
    assert any("confirmation" in note for note in report.suite.notes)
    assert not suite.all_masks() and not suite.notes  # the caller's suite is left alone


def test_a_value_the_reference_never_varies_stays_a_divergence(tmp_path: Path) -> None:
    reference, suite = explored(tmp_path)
    candidate = script(tmp_path, "count.py", WRONG_COUNT)
    report = api.grade(suite, candidate, reference=reference, minimize=False)
    assert not report.agrees
    assert [f.signature for f in report.findings] == ["stdout:content"]
    detail = report.findings[0].divergence.differences[0].detail
    assert "read 2 lines" in detail and "read 3 lines" in detail and "took" not in detail
    # the elapsed time did vary in the confirmation runs and is masked; the count is not
    assert [mask.shape for _, mask in report.suite.all_masks()] == ["took <number> ms"]


def test_a_difference_no_mask_could_explain_costs_no_extra_runs(tmp_path: Path) -> None:
    reference, suite = explored(tmp_path)
    candidate = script(tmp_path, "word.py", WRONG_WORD)
    report = api.grade(suite, candidate, reference=reference, minimize=False)
    assert not report.agrees and report.reference_runs == suite.reference_runs
    assert not report.suite.all_masks()


def test_no_confirmation_without_masking(tmp_path: Path) -> None:
    reference, suite = explored(tmp_path)
    candidate = script(tmp_path, "same.py", SAME_BEHAVIOR)
    report = api.grade(suite, candidate, reference=reference, masking=False, minimize=False)
    assert not report.agrees and report.reference_runs == suite.reference_runs


def obs(stdout: str, stderr: str = "", code: int = 0) -> Observation:
    return Observation(exit_code=code, stdout=stdout.encode(), stderr=stderr.encode())


def test_only_values_differ() -> None:
    assert only_values_differ(obs("took 5 ms\n"), obs("took 9 ms\n"))
    assert only_values_differ(obs("a\nb\n"), obs("b\na\n"))
    assert only_values_differ(obs("at 0x7f00aa10\n"), obs("at 0x7f00bb20\n"))
    assert only_values_differ(obs("", "in /tmp/a/b\n"), obs("", "in /var/x/y/z\n"))
    assert not only_values_differ(obs("took 5 ms\n"), obs("took 9 msec\n"))
    assert not only_values_differ(obs("a\nb\n"), obs("a\n"))
    assert not only_values_differ(obs("took 5 ms\n"), obs("took 5 ms\n", code=1))
    assert not only_values_differ(obs("took 5 ms\n"), obs("", "took 5 ms\n"))
    assert not only_values_differ(obs("x 1\n"), obs("x one\n"))


# Two lines whose order changes from the sixth run of the reference on.
PAIR_REFERENCE = """
import os, sys
path = os.path.join(os.environ["COUNTER_DIR"], "pair")
runs = int(open(path).read()) if os.path.exists(path) else 0
with open(path, "w") as handle:
    handle.write(str(runs + 1))
print("left\\nright" if runs < 5 else "right\\nleft")
"""
PAIR_OTHER_ORDER = 'print("right\\nleft")\n'
PAIR_OTHER_WORD = 'print("right\\nlift")\n'


def test_line_order_of_a_short_output_is_confirmed_with_more_runs(tmp_path: Path) -> None:
    counters = tmp_path / "counters"
    counters.mkdir()
    seeds = tmp_path / "seeds"
    seeds.mkdir()
    (seeds / "1.txt").write_text("x\n")
    reference = script(tmp_path, "pair.py", PAIR_REFERENCE)
    run = RunConfig(timeout=GENEROUS, env=(("COUNTER_DIR", str(counters)),))
    suite = api.explore(
        reference, seeds=seeds, only_seeds=True, use_help=False, run=run, clock_wait=0.0
    )
    assert not suite.all_masks() and suite.reference_runs == 2
    candidate = script(tmp_path, "other_order.py", PAIR_OTHER_ORDER)
    report = api.grade(suite, candidate, reference=reference)
    # runs three to five still print "left" first; three more runs would not have been enough
    assert report.agrees and [mask.kind for _, mask in report.suite.all_masks()] == ["unordered"]
    assert report.reference_runs == suite.reference_runs + 4
    wrong = script(tmp_path, "other_word.py", PAIR_OTHER_WORD)
    report = api.grade(suite, wrong, reference=reference, minimize=False)
    assert not report.agrees and report.reference_runs == suite.reference_runs


def test_runs_for_line_order() -> None:
    assert [runs_for_line_order(n) for n in (0, 1, 2, 3, 4, 5, 6, 50, 5000)] == [
        1, 1, 8, 4, 3, 2, 2, 2, 2,
    ]  # fmt: skip
