"""Exploration: generate test inputs, run the reference, learn classes and masks.

The reference is opaque, so generation is steered by behavior novelty rather than by code
coverage.  Each input's reference run is fingerprinted; an input that reaches a fingerprint
not seen before joins the corpus.  The ``novelty`` strategy picks corpus entries with a
weight that favors rare classes and entries whose mutants found new classes before, and
gives each pick an energy budget (a number of mutants) that grows with its yield.  The
``random`` strategy draws every input independently from the grammar and the original
seeds, with no feedback; it exists as the baseline the evaluation compares against.

Every input is run on the reference at least twice, in differently named scratch
directories, so nondeterminism is measured on the input it affects (see
:mod:`behaves_like.masking`).  When the first run's output contains a date, time or
epoch-like value, the second run is postponed until ``clock_wait`` seconds have passed, so
the clock is perturbed as well; the waits of different inputs overlap, which bounds the added
time to one ``clock_wait`` per exploration.

Masks stay inside the behavior class whose inputs produced the evidence.  Two runs can agree
by chance, though (a timing that prints the same three digits twice), so after the main loop
every input whose class lacks a mask that another class has, and whose output contains a
line of that mask's form, is run up to ``EXTRA_RUNS`` more times.  Evidence found that way
is recorded like any other; without it nothing is masked.

Exploration never looks at a candidate: the resulting suite is the same for every candidate
graded against it.
"""

from __future__ import annotations

import random
import time
from collections import Counter, deque
from dataclasses import dataclass, field, replace

from behaves_like.comparison import compare_observations
from behaves_like.fingerprint import fingerprint
from behaves_like.generate import generate_case, mutate_case
from behaves_like.grammar import Grammar
from behaves_like.masking import (
    Mask,
    clock_sensitive,
    learn_masks,
    matches_template,
    scratch_path_masks,
    streams_of,
)
from behaves_like.model import Case, Observation, RunConfig
from behaves_like.runner import canonical_root, resolve_command, run_case
from behaves_like.suite import BehaviorClass, Suite, SuiteCase

STRATEGIES = ("novelty", "random")
FRESH_SHARE = 0.25  # share of novelty-strategy inputs generated from the grammar, not mutated
MAX_ENERGY = 16
EXTRA_RUNS = 3  # further reference runs of an input that another class makes suspect


@dataclass(frozen=True)
class ExploreConfig:
    budget: int = 200  # number of distinct inputs to run
    time_limit: float | None = None  # stop after this many seconds instead, when given
    seed: int = 0
    strategy: str = "novelty"
    clock_wait: float = 1.1  # seconds between the reference runs of clock-dependent output
    only_seeds: bool = False  # run the seed inputs and nothing else
    run: RunConfig = field(default_factory=RunConfig)


@dataclass
class _Entry:
    case: Case
    fingerprint: str
    picks: int = 0
    finds: int = 0


def second_runs(
    argv: list[str], case: Case, first: Observation, run: RunConfig
) -> list[Observation]:
    """The replicates of ``first``: one more run, and a third when the first two differ
    (more evidence for typing the difference)."""
    replicates = [first, run_case(argv, case, run, label="bb")]
    if compare_observations(first, replicates[1]) is not None:
        replicates.append(run_case(argv, case, run, label="cccc"))
    return replicates


def measure(
    argv: list[str], case: Case, run: RunConfig, *, clock_wait: float = 0.0
) -> list[Observation]:
    """Replicate reference runs of one input under perturbed scratch directory names.

    With ``clock_wait`` the later runs start that many seconds after the first one when its
    output looks clock-dependent.
    """
    first = run_case(argv, case, run, label="a")
    if clock_wait > 0 and clock_sensitive(first):
        time.sleep(clock_wait)
    return second_runs(argv, case, first, run)


def _record(suite: Suite, cls: BehaviorClass, entry: SuiteCase, masks: list[Mask]) -> None:
    """File learned masks: shared ones with the class, the others with the input."""
    for mask in masks:
        if not mask.shared:
            continue
        known = [(m.kind, m.stream, m.pattern) for m in cls.masks]
        if (mask.kind, mask.stream, mask.pattern) not in known:
            cls.masks.append(mask)
    own = [m for m in masks if not m.shared and m not in entry.masks]
    entry.masks = (*entry.masks, *own)


def _suspect(entry: SuiteCase, cls: BehaviorClass, hints: list[Mask]) -> bool:
    """Whether a mask learned in another class could apply to this input's output."""
    have = {(m.kind, m.stream, m.pattern) for m in cls.masks}
    streams = streams_of(entry.expected)
    for hint in hints:
        if (hint.kind, hint.stream, hint.pattern) in have or hint.stream not in streams:
            continue
        lines = streams[hint.stream].split("\n")
        if hint.kind == "unordered":
            if len({line for line in lines if line}) > 1:
                return True
        elif any(matches_template(line, hint) for line in (*lines[:500], *lines[-500:])):
            return True
    return False


def _recheck(suite: Suite, argv: list[str], run: RunConfig) -> int:
    """Re-run inputs that masks of other classes make suspect; returns how many were re-run."""
    by_id = {cls.id: cls for cls in suite.classes}
    rechecked = 0
    for entry in suite.cases:
        hints: dict[tuple[str, str, str], Mask] = {}
        for cls in suite.classes:
            for mask in cls.masks:
                if mask.pattern or mask.kind == "unordered":
                    hints.setdefault((mask.kind, mask.stream, mask.pattern), mask)
        cls = by_id[entry.class_id]
        if entry.flaky or not _suspect(entry, cls, list(hints.values())):
            continue
        rechecked += 1
        replicates = [entry.expected]
        for attempt in range(EXTRA_RUNS):
            replicates.append(run_case(argv, entry.case, run, label="e" * (attempt + 1)))
            suite.reference_runs += 1
            masks, unexplained = learn_masks(replicates)
            if masks or unexplained:
                _record(suite, cls, entry, masks)
                entry.flaky = tuple(unexplained)
                break
    return rechecked


def explore_reference(
    reference: str, grammar: Grammar, config: ExploreConfig | None = None
) -> Suite:
    """Build a suite for ``reference``: inputs, reference behavior, classes and masks."""
    config = config or ExploreConfig()
    if config.strategy not in STRATEGIES:
        raise ValueError(f"strategy must be one of {STRATEGIES}")
    rng = random.Random(config.seed)
    argv = list(resolve_command(reference))
    env = tuple(sorted({**dict(grammar.env), **dict(config.run.env)}.items()))
    run = replace(config.run, env=env)
    suite = Suite(
        reference=reference,
        config={
            "seed": config.seed,
            "budget": config.budget,
            "strategy": config.strategy,
            "clock_wait": config.clock_wait,
            "run": run.to_json(),
        },
        grammar=grammar.to_json(),
    )
    classes: dict[str, BehaviorClass] = {}
    counts: Counter[str] = Counter()
    corpus: list[_Entry] = []
    seen: set[str] = set()
    pending = list(grammar.seeds)
    started = time.monotonic()
    current: _Entry | None = None
    energy = 0
    waiting: deque[tuple[float, int, Observation]] = deque()  # inputs awaiting their second run

    def finish(index: int, first: Observation) -> None:
        """Run the replicates of input ``index`` and record what they show."""
        entry = suite.cases[index]
        replicates = second_runs(argv, entry.case, first, run)
        suite.reference_runs += len(replicates)
        masks, unexplained = learn_masks(replicates)
        _record(suite, by_id[entry.class_id], entry, [*scratch_path_masks(first), *masks])
        entry.flaky = tuple(unexplained)

    def finish_due(now: float) -> None:
        while waiting and now - waiting[0][0] >= config.clock_wait:
            _, index, first = waiting.popleft()
            finish(index, first)

    def next_input() -> tuple[Case, str, _Entry | None]:
        nonlocal current, energy
        if config.strategy == "random":
            if grammar.seeds and rng.random() < 0.5:
                seed = rng.choice(grammar.seeds)
                return mutate_case(seed, grammar, rng, grammar.seeds), "mutated", None
            return generate_case(grammar, rng), "generated", None
        if not corpus:
            return generate_case(grammar, rng), "generated", None
        if energy <= 0 or current is None:
            if rng.random() < FRESH_SHARE:
                return generate_case(grammar, rng), "generated", None
            weights = [
                (1 + e.finds) / ((1 + counts[e.fingerprint]) ** 0.5 * (1 + e.picks) ** 0.5)
                for e in corpus
            ]
            current = rng.choices(corpus, weights=weights)[0]
            current.picks += 1
            energy = min(MAX_ENERGY, 2 * 2 ** min(current.finds, 3))
        energy -= 1
        others = [e.case for e in rng.sample(corpus, min(3, len(corpus)))]
        return mutate_case(current.case, grammar, rng, others), "mutated", current

    by_id: dict[str, BehaviorClass] = {}
    clock_inputs = 0
    duplicates = 0
    while len(suite.cases) < config.budget:
        if config.time_limit is not None and time.monotonic() - started >= config.time_limit:
            break
        if pending:
            case, origin, parent = pending.pop(0), "seed", None
        elif config.only_seeds:
            break
        else:
            case, origin, parent = next_input()
        key = case.key()
        if key in seen:
            duplicates += 1
            if duplicates > 20 * max(config.budget, 50):
                suite.notes.append("generation stopped early: no new distinct inputs")
                break
            continue
        seen.add(key)

        first = run_case(argv, case, run, label="a")
        label = fingerprint(case, first)
        cls = classes.get(label)
        is_new = cls is None
        if cls is None:
            cls = BehaviorClass(id=f"k{len(classes) + 1:03d}", fingerprint=label)
            classes[label] = cls
            by_id[cls.id] = cls
            suite.classes.append(cls)
        suite.cases.append(
            SuiteCase(
                id=f"c{len(suite.cases) + 1:04d}",
                case=case,
                expected=canonical_root(first),
                class_id=cls.id,
                origin=origin,
            )
        )
        if config.clock_wait > 0 and clock_sensitive(first):
            waiting.append((time.monotonic(), len(suite.cases) - 1, first))
            clock_inputs += 1
        else:
            finish(len(suite.cases) - 1, first)
        finish_due(time.monotonic())
        counts[label] += 1
        if is_new and config.strategy == "novelty":
            corpus.append(_Entry(case, label))
            if parent is not None:
                parent.finds += 1
    if waiting:
        time.sleep(max(0.0, config.clock_wait - (time.monotonic() - waiting[-1][0])))
        finish_due(float("inf"))
    rechecked = _recheck(suite, argv, run)
    if rechecked:
        suite.notes.append(
            f"{rechecked} input(s) were run up to {EXTRA_RUNS} more times: their two reference "
            "runs agreed, but another class showed variation in a line of the same form"
        )
    if clock_inputs:
        suite.notes.append(
            f"clock perturbation: {clock_inputs} input(s) whose reference output contains date "
            f"or time values had their second reference run at least {config.clock_wait}s after "
            "the first"
        )
    flaky = sum(1 for c in suite.cases if c.flaky)
    if flaky:
        suite.notes.append(
            f"{flaky} input(s) excluded from scoring: the reference disagreed with itself in a "
            "way no typed mask explains"
        )
    return suite
