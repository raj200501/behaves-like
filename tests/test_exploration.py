"""Exploration: suites are deterministic, masks are measured, flaky references are flagged."""

from __future__ import annotations

from pathlib import Path

from behaves_like import api
from behaves_like.discover import build_grammar
from behaves_like.exploration import ExploreConfig, explore_reference
from behaves_like.model import RunConfig
from behaves_like.suite import Suite
from conftest import script


def explore(reference: str, fast: RunConfig, **options: object) -> Suite:
    options.setdefault("clock_wait", 0.0)
    return api.explore(reference, run=fast, **options)  # type: ignore[arg-type]


def test_same_seed_and_budget_give_the_same_suite(
    reference_cmd: str, seeds_dir: Path, fast: RunConfig
) -> None:
    first = explore(reference_cmd, fast, seeds=seeds_dir, budget=40, seed=3)
    again = explore(reference_cmd, fast, seeds=seeds_dir, budget=40, seed=3)
    other = explore(reference_cmd, fast, seeds=seeds_dir, budget=40, seed=4)
    assert first.to_json() == again.to_json()
    assert [c.case for c in first.cases] != [c.case for c in other.cases]
    assert len(first.cases) == 40 and len({c.case.key() for c in first.cases}) == 40
    assert [c.origin for c in first.cases[:2]] == ["seed", "seed"]
    assert first.reference_runs == 80  # two reference runs per input, no variation seen


def test_a_smaller_budget_is_a_prefix_of_a_larger_one(
    reference_cmd: str, seeds_dir: Path, fast: RunConfig
) -> None:
    for strategy in ("novelty", "random"):
        small = explore(reference_cmd, fast, seeds=seeds_dir, budget=25, strategy=strategy)
        large = explore(reference_cmd, fast, seeds=seeds_dir, budget=50, strategy=strategy)
        assert [c.case for c in large.cases[:25]] == [c.case for c in small.cases]
        assert [c.class_id for c in large.cases[:25]] == [c.class_id for c in small.cases]


def test_suite_round_trips_through_json(
    reference_cmd: str, seeds_dir: Path, fast: RunConfig, tmp_path: Path
) -> None:
    suite = explore(reference_cmd, fast, seeds=seeds_dir, budget=20)
    suite.save(tmp_path / "suite.json")
    assert Suite.load(tmp_path / "suite.json").to_json() == suite.to_json()
    assert "/bl-" not in (tmp_path / "suite.json").read_text()  # no scratch directory names


def test_novelty_guidance_reaches_at_least_as_many_classes_here(
    reference_cmd: str, seeds_dir: Path, fast: RunConfig
) -> None:
    grammar = build_grammar(reference_cmd, None, seeds_dir, fast)
    classes = {}
    for strategy in ("novelty", "random"):
        config = ExploreConfig(budget=120, seed=1, strategy=strategy, clock_wait=0.0, run=fast)
        classes[strategy] = len(explore_reference(reference_cmd, grammar, config).classes)
    assert classes["novelty"] >= 5 and classes["random"] >= 5


def test_only_seeds_runs_nothing_else(reference_cmd: str, seeds_dir: Path, fast: RunConfig) -> None:
    suite = explore(reference_cmd, fast, seeds=seeds_dir, only_seeds=True)
    assert [c.origin for c in suite.cases] == ["seed", "seed"]


def test_time_limit_stops_generation(reference_cmd: str, fast: RunConfig) -> None:
    suite = explore(reference_cmd, fast, budget=100_000, time_limit=1.0)
    assert 3 <= len(suite.cases) < 2000


PID_PROGRAM = """
import os, sys
data = sys.stdin.read()
print("worker", os.getpid(), "handled", len(data.splitlines()), "lines")
sys.stdout.write(data.upper())
"""


def test_pid_in_output_is_masked_with_evidence(tmp_path: Path, fast: RunConfig) -> None:
    reference = script(tmp_path, "pid_ref.py", PID_PROGRAM)
    same = script(tmp_path, "pid_same.py", PID_PROGRAM)
    wrong = script(tmp_path, "pid_bug.py", PID_PROGRAM.replace("data.upper()", "data.lower()"))
    suite = explore(reference, fast, budget=25, use_help=False)
    assert not any(c.flaky for c in suite.cases)
    shapes = {mask.shape for _, mask in suite.all_masks()}
    assert shapes == {"worker <number> handled {number} lines"}
    assert all(cls.masks for cls in suite.classes)  # each class has its own evidence
    assert api.grade(suite, same).agrees
    assert not api.grade(suite, same, masking=False).agrees  # the pid differs on every run
    report = api.grade(suite, wrong, reference=reference)
    assert not report.agrees and report.findings
    assert {f.signature for f in report.findings} == {"stdout:case"}
    # the reproducer is one-minimal: a single letter that the variant does not uppercase
    smallest = min(report.findings, key=lambda f: f.size)
    assert smallest.one_minimal and len(smallest.case.stdin) == 1 and not smallest.case.args


FLAKY_PROGRAM = """
import random, sys
data = sys.stdin.read()
if "flaky" in sys.argv:
    print(random.choice(["red", "green", "blue", "cyan", "pink", "grey", "teal", "plum"]))
sys.stdout.write(data)
"""


def test_unexplained_reference_variation_is_flagged_and_not_scored(
    tmp_path: Path, fast: RunConfig
) -> None:
    reference = script(tmp_path, "flaky.py", FLAKY_PROGRAM)
    seeds = tmp_path / "seeds"
    seeds.mkdir()
    for index in range(4):
        (seeds / f"{index}.case.json").write_text(f'{{"args": ["flaky"], "stdin": "{index}\\n"}}')
    (seeds / "stable.txt").write_text("stable\n")
    suite = explore(reference, fast, seeds=seeds, only_seeds=True, use_help=False)
    flaky = [c for c in suite.cases if c.flaky]
    assert 3 <= len(flaky) <= 4  # two runs can pick the same word by chance (1 in 8)
    assert all("no typed mask explains" in reason for c in flaky for reason in c.flaky)
    assert not suite.all_masks()  # unexplained variation is never masked
    assert any("excluded from scoring" in note for note in suite.notes)
    report = api.grade(suite, reference)
    assert len(report.scored) == len(suite.cases) - len(flaky)
    assert report.to_json()["flaky"][0]["reasons"]


CLOCK_PROGRAM = """
import sys, time
sys.stdout.write(time.strftime("%H:%M:%S") + "\\n" + sys.stdin.read())
"""


def test_clock_dependent_output_gets_a_delayed_second_run(tmp_path: Path, fast: RunConfig) -> None:
    reference = script(tmp_path, "clock.py", CLOCK_PROGRAM)
    seeds = tmp_path / "seeds"
    seeds.mkdir()
    (seeds / "a.txt").write_text("a\n")
    (seeds / "b.txt").write_text("b\nb\nb\n")
    suite = explore(reference, fast, seeds=seeds, only_seeds=True, use_help=False, clock_wait=1.05)
    # a bare time has no literal context: each input carries its own mask for line 1
    assert [[m.kind for m in c.masks] for c in suite.cases] == [["timestamp"], ["timestamp"]]
    assert all(m.line == 0 and not m.shared for c in suite.cases for m in c.masks)
    assert any("clock perturbation" in note for note in suite.notes)
    assert api.grade(suite, reference).agrees
    unmeasured = explore(reference, fast, seeds=seeds, only_seeds=True, use_help=False)
    assert not unmeasured.all_masks()  # with the wait disabled both runs print the same second


COINCIDENCE_PROGRAM = """
import os, sys
data = sys.stdin.read()
path = os.path.join(os.environ["COUNTER_DIR"], data.strip())
runs = int(open(path).read()) if os.path.exists(path) else 0
with open(path, "w") as handle:
    handle.write(str(runs + 1))
if data.startswith("steady"):
    # the timing repeats in the first two runs of this input and differs from the third on
    print("took", 5 if runs < 2 else 5 + runs, "ms")
else:
    print("took", 7 + runs, "ms")
    print("done")
"""


def test_agreeing_runs_are_repeated_when_another_class_shows_variation(
    tmp_path: Path, fast: RunConfig
) -> None:
    counters = tmp_path / "counters"
    counters.mkdir()
    reference = script(tmp_path, "coincide.py", COINCIDENCE_PROGRAM)
    seeds = tmp_path / "seeds"
    seeds.mkdir()
    (seeds / "1.txt").write_text("steady\n")
    (seeds / "2.txt").write_text("varying\n")
    run = RunConfig(timeout=3.0, env=(("COUNTER_DIR", str(counters)),))
    suite = explore(reference, run, seeds=seeds, only_seeds=True, use_help=False)
    steady, varying = suite.cases
    assert steady.class_id != varying.class_id
    by_id = {cls.id: cls for cls in suite.classes}
    assert [m.shape for m in by_id[varying.class_id].masks] == ["took <number> ms"]
    # the steady input's two runs agreed; the mask of the other class made it suspect, a
    # third run showed the variation, and only then was its own class given the mask
    assert [m.shape for m in by_id[steady.class_id].masks] == ["took <number> ms"]
    assert set(by_id[steady.class_id].masks[0].evidence) == {"5", "7"}
    assert suite.reference_runs == 2 + 3 + 1
    assert any("run up to 3 more times" in note for note in suite.notes)
