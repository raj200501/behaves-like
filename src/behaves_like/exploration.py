"""Exploration: generate test inputs, run the reference, learn classes and masks.

The reference is opaque, so generation is steered by behavior novelty rather than by code
coverage.  Each input's reference run is fingerprinted; an input that reaches a fingerprint
not seen before joins the corpus.  The ``novelty`` strategy has two sources of inputs: a
fresh draw from the grammar, and a mutant of a corpus entry.  It divides its inputs between
them according to how often each has recently led to a new class (``mutation_share``), so
it follows whichever source is paying off for the program at hand and moves to the other
one when that source dries up.  Corpus entries are picked with a weight that favors rare
classes and entries whose mutants found new classes before, and each pick gets an energy
budget (a number of mutants) that grows with its yield.  The ``random`` strategy draws
every input independently from the grammar and the original seeds, with no feedback; it
exists as the baseline the evaluation compares against.

Every input is run on the reference at least twice, in differently named scratch
directories, so nondeterminism is measured on the input it affects (see
:mod:`behaves_like.masking`).  When the first run's output contains a date, time or
epoch-like value, the second run is postponed until ``clock_wait`` seconds have passed, so
the clock is perturbed as well; the waits of different inputs overlap, which bounds the added
time to one ``clock_wait`` per exploration.

Masks stay inside the behavior class whose inputs produced the evidence.  Two runs can agree
by chance, though (a timing that prints the same three digits twice, two lines that come out
in the same order twice), so after the main loop every input whose class lacks a mask that
another class has is run again when that mask could apply to it: up to ``EXTRA_RUNS`` more
times when its output contains a line of the mask's form, and for a line-order mask as often
as :func:`behaves_like.masking.runs_for_line_order` asks for an output with that many
lines.  Evidence found that way is recorded like any other; without it nothing is masked.
Variation that no typed mask explains has no form to look for.  When an input shows it, the
other inputs of its class are run ``EXTRA_RUNS`` more times each, and those that vary too
are flagged and left unscored like the first.

Exploration never looks at a candidate: the resulting suite is the same for every candidate
graded against it.
"""

from __future__ import annotations

import random
import sys
import time
from collections import Counter, deque
from collections.abc import Sequence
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
    runs_for_line_order,
    scratch_path_masks,
    streams_of,
)
from behaves_like.model import Case, Observation, RunConfig
from behaves_like.runner import canonical_root, reference_command, run_case
from behaves_like.suite import BehaviorClass, Suite, SuiteCase

STRATEGIES = ("novelty", "random")
WINDOW = 40  # recent inputs per source whose yield of new classes steers the novelty strategy
SHARPNESS = 3  # how strongly the source with the better recent yield is preferred
MIN_SHARE = 0.1  # neither source of inputs gets less than this share
MAX_ENERGY = 16
EXTRA_RUNS = 3  # further reference runs of an input with a line of a form that varies elsewhere


@dataclass(frozen=True)
class ExploreConfig:
    budget: int | None = 200  # number of distinct inputs to run; None: until the time limit
    time_limit: float | None = None  # stop after this many seconds (and at least one input)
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


def mutation_share(generated: Sequence[bool], mutated: Sequence[bool]) -> float:
    """Share of the next inputs to take from corpus mutation rather than the grammar.

    The arguments say, for the recent inputs of each source, whether the input reached a new
    class.  The two smoothed yields are raised to the power SHARPNESS and the inputs divided
    in that proportion: equal yields (and no data at all) give one half, a source with twice
    the yield of the other gets eight ninths.  The share stays within MIN_SHARE of either
    end, so a source that stopped paying off is still tried often enough to notice when
    that changes.
    """
    fresh = (sum(generated) + 1) / (len(generated) + 2)
    mutant = (sum(mutated) + 1) / (len(mutated) + 2)
    fresh, mutant = fresh**SHARPNESS, mutant**SHARPNESS
    return min(1 - MIN_SHARE, max(MIN_SHARE, mutant / (fresh + mutant)))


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


def record_masks(suite: Suite, cls: BehaviorClass, entry: SuiteCase, masks: list[Mask]) -> None:
    """File learned masks: shared ones with the class, the others with the input."""
    for mask in masks:
        if not mask.shared:
            continue
        known = [(m.kind, m.stream, m.pattern) for m in cls.masks]
        if (mask.kind, mask.stream, mask.pattern) not in known:
            cls.masks.append(mask)
    own = [m for m in masks if not m.shared and m not in entry.masks]
    entry.masks = (*entry.masks, *own)


def _extra_runs(entry: SuiteCase, cls: BehaviorClass, hints: list[Mask]) -> int:
    """How many more reference runs the masks learned in other classes call for on this input.

    A line template counts when a line of the output has its form.  A line-order mask counts
    when the two runs made so far are too few to rule out that the lines of that stream came
    out in the same order by chance.
    """
    have = {(m.kind, m.stream, m.pattern) for m in cls.masks}
    streams = streams_of(entry.expected)
    extra = 0
    for hint in hints:
        if (hint.kind, hint.stream, hint.pattern) in have or hint.stream not in streams:
            continue
        lines = streams[hint.stream].split("\n")
        if hint.kind == "unordered":
            distinct = len({line for line in lines if line})
            extra = max(extra, runs_for_line_order(distinct) - 2)
        elif any(matches_template(line, hint) for line in (*lines[:500], *lines[-500:])):
            extra = max(extra, EXTRA_RUNS)
    return extra


def _recheck(suite: Suite, argv: list[str], run: RunConfig) -> tuple[int, int]:
    """Re-run inputs whose two runs agreed although other inputs make them suspect.

    First the inputs to which a mask of another class could apply, then the inputs of
    classes in which some input varied in a way no typed mask explains: variation of that
    kind has no form to look for, so every input of the class is run again.  Returns the
    number of inputs that were run again and the number of runs that took.
    """
    by_id = {cls.id: cls for cls in suite.classes}
    spent: dict[int, int] = {}  # extra runs made so far, by position of the input

    def again(index: int, extra: int) -> None:
        entry = suite.cases[index]
        replicates = [entry.expected]
        for attempt in range(extra):
            replicates.append(run_case(argv, entry.case, run, label="e" * (attempt + 1)))
            spent[index] = spent.get(index, 0) + 1
            masks, unexplained = learn_masks(replicates)
            if masks or unexplained:
                record_masks(suite, by_id[entry.class_id], entry, masks)
                entry.flaky = tuple(unexplained)
                break

    for index, entry in enumerate(suite.cases):
        hints: dict[tuple[str, str, str], Mask] = {}
        for cls in suite.classes:
            for mask in cls.masks:
                if mask.pattern or mask.kind == "unordered":
                    hints.setdefault((mask.kind, mask.stream, mask.pattern), mask)
        if not entry.flaky:
            again(index, _extra_runs(entry, by_id[entry.class_id], list(hints.values())))
    unexplained_in = {entry.class_id for entry in suite.cases if entry.flaky}
    for index, entry in enumerate(suite.cases):
        if not entry.flaky and entry.class_id in unexplained_in:
            again(index, EXTRA_RUNS - spent.get(index, 0))
    suite.reference_runs += sum(spent.values())
    return len(spent), sum(spent.values())


def explore_reference(
    reference: str, grammar: Grammar, config: ExploreConfig | None = None
) -> Suite:
    """Build a suite for ``reference``: inputs, reference behavior, classes and masks."""
    config = config or ExploreConfig()
    if config.strategy not in STRATEGIES:
        raise ValueError(f"strategy must be one of {STRATEGIES}")
    if config.budget is None and config.time_limit is None and not config.only_seeds:
        raise ValueError("an input budget or a time limit is needed")
    rng = random.Random(config.seed)
    argv = reference_command(reference)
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
    if config.time_limit is not None:  # such a suite depends on the speed of the machine
        suite.config["time_limit"] = config.time_limit
    budget = config.budget if config.budget is not None else sys.maxsize
    classes: dict[str, BehaviorClass] = {}
    counts: Counter[str] = Counter()
    corpus: list[_Entry] = []
    seen: set[str] = set()
    pending = list(grammar.seeds)
    started = time.monotonic()
    current: _Entry | None = None
    energy = 0
    waiting: deque[tuple[float, int, Observation]] = deque()  # inputs awaiting their second run
    recent: dict[str, deque[bool]] = {  # did the last inputs of each source find a new class?
        "generated": deque(maxlen=WINDOW),
        "mutated": deque(maxlen=WINDOW),
    }

    def finish(index: int, first: Observation) -> None:
        """Run the replicates of input ``index`` and record what they show."""
        entry = suite.cases[index]
        replicates = second_runs(argv, entry.case, first, run)
        suite.reference_runs += len(replicates)
        masks, unexplained = learn_masks(replicates)
        record_masks(suite, by_id[entry.class_id], entry, [*scratch_path_masks(first), *masks])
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
        share = mutation_share(recent["generated"], recent["mutated"])
        if not corpus or rng.random() >= share:
            return generate_case(grammar, rng), "generated", None
        if energy <= 0 or current is None:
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
    while len(suite.cases) < budget:
        # the first input always runs: a slow machine gets a small suite, never an empty one
        out_of_time = (
            config.time_limit is not None and time.monotonic() - started >= config.time_limit
        )
        if out_of_time and suite.cases:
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
            if duplicates > 20 * max(config.budget or len(seen), 50):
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
        if origin in recent:
            recent[origin].append(is_new)
        if is_new and config.strategy == "novelty":
            corpus.append(_Entry(case, label))
            if parent is not None:
                parent.finds += 1
    if waiting:
        time.sleep(max(0.0, config.clock_wait - (time.monotonic() - waiting[-1][0])))
        finish_due(float("inf"))
    rechecked, extra_runs = _recheck(suite, argv, run)
    if rechecked:
        suite.notes.append(
            f"{rechecked} input(s) were run again on the reference ({extra_runs} run(s)): their "
            "two runs agreed, but another class showed variation in a line of the same form or "
            "in the order of its lines, or an input of their own class varied in a way no "
            "typed mask explains"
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
