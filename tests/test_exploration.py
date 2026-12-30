"""Exploration: suites are deterministic, masks are measured, flaky references are flagged."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from behaves_like import api
from behaves_like.discover import build_grammar
from behaves_like.exploration import MIN_SHARE, ExploreConfig, explore_reference, mutation_share
from behaves_like.model import RunConfig
from behaves_like.suite import Suite
from conftest import GENEROUS, script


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


def test_generation_needs_a_budget_or_a_time_limit(reference_cmd: str, fast: RunConfig) -> None:
    with pytest.raises(ValueError, match="an input budget or a time limit is needed"):
        explore(reference_cmd, fast, budget=None)
    suite = explore(reference_cmd, fast, budget=None, time_limit=0.5)
    assert suite.cases and suite.config["budget"] is None and suite.config["time_limit"] == 0.5
    # a limit no machine reaches, so that the budget is what ends the generation
    both = explore(reference_cmd, fast, budget=3, time_limit=1e9)
    assert len(both.cases) == 3 and both.config["budget"] == 3 and both.config["time_limit"] == 1e9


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
    """Decided without a stopwatch: the limit has passed before a second input is drawn.

    The first input always runs, whatever the limit and however slow the machine, and its
    runs take longer than a nanosecond.  So the suite has exactly one input, where the
    budget would allow 100000.
    """
    suite = explore(reference_cmd, fast, budget=100_000, time_limit=1e-9)
    assert len(suite.cases) == 1 and suite.config["time_limit"] == 1e-9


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
    print("".join(random.choice("ghijklmnopqrstuvwxyz") for _ in range(12)))  # never twice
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
    assert [c.case.stdin for c in flaky] == [b"0\n", b"1\n", b"2\n", b"3\n"]
    assert all("no typed mask explains" in reason for c in flaky for reason in c.flaky)
    assert not suite.all_masks()  # unexplained variation is never masked
    assert any("excluded from scoring" in note for note in suite.notes)
    report = api.grade(suite, reference)
    assert len(report.scored) == len(suite.cases) - len(flaky)
    assert report.to_json()["flaky"][0]["reasons"]


SCHEDULED_PROGRAM = """
import pathlib, sys
data = sys.stdin.read()
counter = pathlib.Path(__file__).with_name("runs-" + data.strip())
seen = int(counter.read_text()) if counter.exists() else 0
counter.write_text(str(seen + 1))
words = {"early": ["red", "plum"], "late": ["red", "red", "red", "teal"], "never": ["red"]}
mine = words[data.strip()]
print(mine[min(seen, len(mine) - 1)])  # the word printed on this run of this input
sys.stdout.write(data)
"""


def test_an_input_that_agreed_by_chance_is_run_again_when_its_class_is_flaky(
    tmp_path: Path, fast: RunConfig
) -> None:
    """Unexplained variation with few outcomes: two runs of an input agree now and then.

    "early" differs on its second run and is flagged at once.  "late" prints the same word
    twice and another one on its fourth run; it is found only because an input of its class
    was flaky and it is therefore run again.  "never" does not vary and stays scored.
    """
    reference = script(tmp_path, "scheduled.py", SCHEDULED_PROGRAM)
    seeds = tmp_path / "seeds"
    seeds.mkdir()
    for index, word in enumerate(["early", "late", "never"]):
        (seeds / f"{index}.case.json").write_text(f'{{"args": [], "stdin": "{word}\\n"}}')
    suite = explore(reference, fast, seeds=seeds, only_seeds=True, use_help=False)
    assert len({c.class_id for c in suite.cases}) == 1
    assert [bool(c.flaky) for c in suite.cases] == [True, True, False]
    assert suite.reference_runs == 3 + 4 + 5
    assert any("2 input(s) were run again on the reference (5 run(s))" in n for n in suite.notes)
    assert any("2 input(s) excluded from scoring" in note for note in suite.notes)
    report = api.grade(suite, reference)
    assert [r.case.case.stdin for r in report.scored] == [b"never\n"] and report.agrees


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
    # with the wait disabled both runs of an input print the same second: nothing is learned
    assert not explore_within_one_second(reference, fast, seeds).all_masks()


def explore_within_one_second(reference: str, fast: RunConfig, seeds: Path) -> Suite:
    """Explore without the wait so that every reference run falls into one second of the clock.

    Two runs of an input print the same second only if the clock does not tick between them,
    which no fixed delay guarantees.  The exploration therefore starts just after a tick and
    is kept only if the clock still shows that second when it returns: then every run in
    between printed it.  A loaded machine can need more than one attempt; after five the test
    is skipped instead of being decided by the clock.
    """
    for _ in range(5):
        time.sleep(1.0 - time.time() % 1.0)
        second = int(time.time())
        suite = explore(reference, fast, seeds=seeds, only_seeds=True, use_help=False)
        if int(time.time()) == second:
            return suite
    pytest.skip("five explorations in a row did not fit between two ticks of the clock")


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
    run = RunConfig(timeout=GENEROUS, env=(("COUNTER_DIR", str(counters)),))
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
    assert any("1 input(s) were run again on the reference (1 run(s))" in n for n in suite.notes)


# Prints the words of a line in an order that depends on how often this input has been run:
# "many" changes on every run, "pair" from its sixth run on, the digits never.
ORDER_PROGRAM = """
import os, sys
word = sys.stdin.read().strip()
path = os.path.join(os.environ["COUNTER_DIR"], word)
runs = int(open(path).read()) if os.path.exists(path) else 0
with open(path, "w") as handle:
    handle.write(str(runs + 1))
lines = {"many": ["x", "y", "z"], "pair": ["left", "right"]}.get(word, ["1", "2", "3", "4", "5"])
if (word == "many" and runs % 2) or (word == "pair" and runs >= 5):
    lines.reverse()
print("\\n".join(lines))
"""


def test_short_outputs_get_more_runs_when_line_order_varies_elsewhere(tmp_path: Path) -> None:
    counters = tmp_path / "counters"
    counters.mkdir()
    reference = script(tmp_path, "order.py", ORDER_PROGRAM)
    seeds = tmp_path / "seeds"
    seeds.mkdir()
    for number, word in enumerate(["many", "pair", "digits"], start=1):
        (seeds / f"{number}.txt").write_text(word + "\n")
    run = RunConfig(timeout=GENEROUS, env=(("COUNTER_DIR", str(counters)),))
    suite = explore(reference, run, seeds=seeds, only_seeds=True, use_help=False)
    many, pair, digits = suite.cases
    assert len({many.class_id, pair.class_id, digits.class_id}) == 3
    kinds = {cls.id: [m.kind for m in cls.masks] for cls in suite.classes}
    assert kinds[many.class_id] == ["unordered"]
    # two lines agree in order half the time, so the pair was run until that was unlikely
    # to be chance; its sixth run showed the other order
    assert kinds[pair.class_id] == ["unordered"]
    # five lines in the same order twice are not chance: no further runs, no mask
    assert kinds[digits.class_id] == []
    assert not any(case.flaky for case in suite.cases)
    assert suite.reference_runs == 3 + (2 + 4) + 2
    assert any("1 input(s) were run again on the reference (4 run(s))" in n for n in suite.notes)


def test_mutation_share_follows_the_recent_yield_of_each_source() -> None:
    assert mutation_share([], []) == 0.5
    assert mutation_share([True] * 10, [True] * 10) == 0.5
    assert mutation_share([True] * 38, [False] * 38) == MIN_SHARE
    assert mutation_share([False] * 38, [True] * 38) == 1 - MIN_SHARE
    # 3 of 8 against 1 of 8: smoothed yields 0.4 and 0.2, cubed 8 to 1
    share = mutation_share([True, True, True] + [False] * 5, [True] + [False] * 7)
    assert abs(share - 1 / 9) < 1e-12
    assert mutation_share([False] * 40, [False] * 40) == 0.5
