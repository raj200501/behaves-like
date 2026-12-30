"""The operations behind the command line, as a Python API.

``explore`` builds a suite from the reference alone, ``replay`` grades a candidate against a
suite, ``compare`` does both and shrinks every divergence, ``minimize`` shrinks one failing
input.  All of them are deterministic for a deterministic reference: the same seed and
budget give the same suite and the same score.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from behaves_like import __version__
from behaves_like.comparison import Divergence, compare_observations
from behaves_like.discover import build_grammar
from behaves_like.exploration import ExploreConfig, explore_reference, measure, record_masks
from behaves_like.fingerprint import fingerprint
from behaves_like.masking import (
    Mask,
    learn_masks,
    only_values_differ,
    reordered_lines,
    runs_for_line_order,
    scratch_path_masks,
)
from behaves_like.minimization import MinimizeResult, minimize_case
from behaves_like.model import Case, Observation, RunConfig
from behaves_like.runner import canonical_root, reference_command, resolve_command, run_case
from behaves_like.score import Score, saturation, score_outcomes
from behaves_like.suite import BehaviorClass, CaseResult, Suite, SuiteCase, run_suite

REPORT_SCHEMA = "behaves-like/report/1"


@dataclass
class Finding:
    """One distinct divergence: a (minimized) reproducer and how the candidate differs on it."""

    signature: str
    case: Case
    expected: Observation
    actual: Observation
    divergence: Divergence
    masks: tuple[Mask, ...]
    source_case: str  # id of the suite input the reproducer was derived from
    class_ids: tuple[str, ...]  # behavior classes with inputs showing this signature
    inputs_with_signature: int
    original_size: int
    size: int
    one_minimal: bool
    minimize_tests: int = 0

    def to_json(self) -> dict[str, Any]:
        return {
            "signature": self.signature,
            "inputs_with_signature": self.inputs_with_signature,
            "classes": list(self.class_ids),
            "source_case": self.source_case,
            "reproducer": self.case.to_json(),
            "original_size": self.original_size,
            "size": self.size,
            "one_minimal": self.one_minimal,
            "minimize_tests": self.minimize_tests,
            "differences": [d.to_json() for d in self.divergence.differences],
            "expected": self.expected.to_json(),
            "actual": canonical_root(self.actual).to_json(),
        }


@dataclass
class Report:
    """Result of grading one candidate against one suite."""

    reference: str
    candidate: str
    suite: Suite
    results: list[CaseResult]
    score: Score
    findings: list[Finding] = field(default_factory=list)
    stderr: str = "exact"
    masking: bool = True
    elapsed: float = 0.0
    candidate_runs: int = 0  # one per input, plus those spent on minimization
    reference_runs: int = 0  # exploration, confirmation and minimization
    confirmation_runs: int = 0  # reference runs made to confirm value-only divergences
    minimization_runs: int = 0  # reference and candidate runs spent on shrinking
    minimization_seconds: float = 0.0
    not_reproduced: int = 0  # diverging inputs that agreed when both programs were run again

    @property
    def graded(self) -> bool:
        """False when no input could be scored, so that there is no verdict either way."""
        return bool(self.scored)

    @property
    def agrees(self) -> bool:
        """True when the candidate agrees with the reference on every behavior class."""
        return self.graded and self.score.perfect

    @property
    def scored(self) -> list[CaseResult]:
        return [r for r in self.results if not r.case.flaky]

    def saturation(self, window: int = 100) -> list[int]:
        return saturation([c.class_id for c in self.suite.cases], window)

    def regression_suite(self) -> Suite:
        """A suite holding only the reproducers, replayable without the generator."""
        classes: dict[str, BehaviorClass] = {}
        cases: list[SuiteCase] = []
        for index, finding in enumerate(self.findings, start=1):
            label = fingerprint(finding.case, finding.expected)
            cls = classes.setdefault(
                label, BehaviorClass(id=f"r{len(classes) + 1:03d}", fingerprint=label)
            )
            for mask in finding.masks:
                if mask.shared and mask not in cls.masks:
                    cls.masks.append(mask)
            cases.append(
                SuiteCase(
                    id=f"r{index:04d}",
                    case=finding.case,
                    expected=finding.expected,
                    class_id=cls.id,
                    origin="minimized",
                    masks=tuple(m for m in finding.masks if not m.shared),
                )
            )
        return Suite(
            reference=self.reference,
            cases=cases,
            classes=list(classes.values()),
            config=dict(self.suite.config),
            notes=[f"regression suite: {len(cases)} reproducer(s) found against {self.candidate}"],
        )

    def to_json(self) -> dict[str, Any]:
        per_class: dict[str, list[int]] = {}
        for result in self.scored:
            tally = per_class.setdefault(result.case.class_id, [0, 0])
            tally[0] += 1
            tally[1] += 1 if result.agrees else 0
        return {
            "schema": REPORT_SCHEMA,
            "tool_version": __version__,
            "reference": self.reference,
            "candidate": self.candidate,
            "agrees": self.agrees,
            "graded": self.graded,
            "config": {**self.suite.config, "stderr": self.stderr, "masking": self.masking},
            "score": self.score.to_json(),
            "strength": {
                "inputs": len(self.results),
                "scored_inputs": len(self.scored),
                "classes": len(self.suite.classes),
                "saturation": {"window": 100, "new_classes": self.saturation()},
            },
            "classes": [
                {
                    "id": cls.id,
                    "fingerprint": cls.fingerprint,
                    "inputs": per_class.get(cls.id, [0, 0])[0],
                    "agree": per_class.get(cls.id, [0, 0])[1],
                    "masks": [m.to_json() for m in cls.masks],
                }
                for cls in self.suite.classes
            ],
            "masks": [{"scope": scope, **m.to_json()} for scope, m in self.suite.all_masks()],
            "flaky": [
                {"id": c.id, "input": c.case.to_json(), "reasons": list(c.flaky)}
                for c in self.suite.cases
                if c.flaky
            ],
            "findings": [f.to_json() for f in self.findings],
            "not_reproduced": self.not_reproduced,
            "notes": list(self.suite.notes),
            "runs": {
                "reference": self.reference_runs,
                "candidate": self.candidate_runs,
                "confirmation": self.confirmation_runs,
                "minimization": self.minimization_runs,
            },
            "elapsed_seconds": round(self.elapsed, 3),
        }


def explore(
    reference: str,
    *,
    spec: Path | None = None,
    seeds: Path | None = None,
    budget: int | None = 200,
    time_limit: float | None = None,
    seed: int = 0,
    strategy: str = "novelty",
    run: RunConfig | None = None,
    use_help: bool = True,
    clock_wait: float = 1.1,
    only_seeds: bool = False,
) -> Suite:
    """Learn grammar, behavior classes and masks from the reference alone; return a suite."""
    run = run or RunConfig()
    reference_command(reference)  # fail before anything is run if it cannot be started
    grammar = build_grammar(reference, spec, seeds, run, use_help=use_help)
    config = ExploreConfig(
        budget=budget,
        time_limit=time_limit,
        seed=seed,
        strategy=strategy,
        clock_wait=clock_wait,
        only_seeds=only_seeds,
        run=run,
    )
    return explore_reference(reference, grammar, config)


@dataclass
class _Runs:
    """Program runs made while reproducing and shrinking divergences."""

    reference: int = 0
    candidate: int = 0


def _divergence_test(
    ref_argv: list[str],
    cand_argv: list[str],
    signature: str,
    shared: list[Mask],
    run: RunConfig,
    stderr: str,
    masking: bool,
    runs: _Runs,
) -> Callable[[Case], bool]:
    """Predicate for minimization: the candidate still diverges with the same signature."""

    def still_fails(case: Case) -> bool:
        first = run_case(ref_argv, case, run, label="a")
        actual = run_case(cand_argv, case, run, label="cand")
        runs.reference += 1
        runs.candidate += 1
        found = compare_observations(first, actual, shared, stderr=stderr, masking=masking)
        if found is None or found.signature != signature:
            return False
        second = run_case(ref_argv, case, run, label="bb")
        runs.reference += 1
        learned, unexplained = learn_masks([first, second])
        if unexplained:
            return False
        masks = [*shared, *learned]
        found = compare_observations(first, actual, masks, stderr=stderr, masking=masking)
        return found is not None and found.signature == signature

    return still_fails


def _reproduce(
    ref_argv: list[str],
    cand_argv: list[str],
    case: Case,
    shared: list[Mask],
    run: RunConfig,
    stderr: str,
    masking: bool,
    clock_wait: float,
    runs: _Runs,
) -> tuple[Observation, Observation, Divergence | None, list[Mask]]:
    """Final reference and candidate observations for a reproducer, with its masks."""
    replicates = measure(ref_argv, case, run, clock_wait=clock_wait)
    learned, _ = learn_masks(replicates)
    masks = [*shared, *scratch_path_masks(replicates[0]), *learned]
    actual = run_case(cand_argv, case, run, label="cand")
    runs.reference += len(replicates)
    runs.candidate += 1
    found = compare_observations(replicates[0], actual, masks, stderr=stderr, masking=masking)
    return canonical_root(replicates[0]), actual, found, masks


CONFIRM_RUNS = 3  # further reference runs for an input whose divergence a mask could explain;
# more when only the order of a few lines differs (see masking.runs_for_line_order)
CONFIRM_QUIET = 2  # inputs of one class that may show no variation before the class is left alone


def _private_copy(suite: Suite) -> Suite:
    """A copy whose masks, flaky marks and notes can change without touching ``suite``."""
    return Suite(
        reference=suite.reference,
        cases=[replace(case) for case in suite.cases],
        classes=[replace(cls, masks=list(cls.masks)) for cls in suite.classes],
        config=dict(suite.config),
        grammar=suite.grammar,
        notes=list(suite.notes),
        reference_runs=suite.reference_runs,
    )


def _confirm(
    suite: Suite, results: list[CaseResult], ref_argv: list[str], stderr: str
) -> tuple[list[CaseResult], int]:
    """Re-measure the reference on inputs whose divergence a mask could explain.

    Two reference runs can print the same value by chance; nothing is learned then, and a
    candidate that prints another value looks divergent.  When a candidate differs from the
    stored behavior only in typed values or line order, the reference is therefore run up to
    CONFIRM_RUNS more times on that input (more often when the difference is the order of a
    few lines, which agrees by chance more easily), and variation it shows is recorded
    exactly as in exploration.  After CONFIRM_QUIET inputs of a class showed none, the class
    is left alone.  Returns the results compared again under the masks now in force, and the
    runs made.
    """
    run = suite.run_config()
    by_id = {cls.id: cls for cls in suite.classes}
    quiet: dict[str, int] = {}
    runs = examined = explained = 0

    def compared(result: CaseResult) -> Divergence | None:
        masks = suite.masks_for(result.case)
        return compare_observations(result.case.expected, result.actual, masks, stderr=stderr)

    for result in results:
        entry = result.case
        if (
            result.divergence is None
            or entry.flaky
            or quiet.get(entry.class_id, 0) >= CONFIRM_QUIET
        ):
            continue
        if compared(result) is None or not only_values_differ(entry.expected, result.actual):
            continue
        examined += 1
        replicates = [entry.expected]
        reordered = reordered_lines(entry.expected, result.actual)
        wanted = 0 if reordered is None else runs_for_line_order(reordered) - 2
        for attempt in range(max(CONFIRM_RUNS, wanted)):
            replicates.append(run_case(ref_argv, entry.case, run, label="f" * (attempt + 1)))
            runs += 1
            masks, unexplained = learn_masks(replicates)
            if masks or unexplained:
                record_masks(suite, by_id[entry.class_id], entry, masks)
                entry.flaky = tuple(unexplained)
                break
        else:
            quiet[entry.class_id] = quiet.get(entry.class_id, 0) + 1
        if entry.flaky or compared(result) is None:
            explained += 1
    if examined:
        suite.notes.append(
            f"confirmation: {examined} input(s) on which the candidate differed only in values"
            f" or line order were run again on the reference ({runs} run(s));"
            f" for {explained} of them the reference itself varies there"
        )
    again = [
        result
        if result.divergence is None
        else CaseResult(result.case, result.actual, compared(result))
        for result in results
    ]
    return again, runs


def grade(
    suite: Suite,
    candidate: str,
    *,
    reference: str | None = None,
    stderr: str = "exact",
    masking: bool = True,
    jobs: int = 1,
    minimize: bool = True,
    per_signature: int = 2,
    max_tests: int = 300,
) -> Report:
    """Run ``candidate`` on ``suite``, score it, and reduce its divergences to findings.

    With ``reference`` given (and ``minimize`` on), up to ``per_signature`` failing inputs per
    divergence signature are shrunk to one-minimal reproducers; findings are then
    deduplicated by reproducer and signature.  Without a reference the smallest failing
    input of each signature is reported as is.

    With ``reference`` given, a divergence that consists only of values a mask could cover
    is first confirmed by further reference runs (see ``_confirm``).  ``suite`` itself is
    never changed; the report carries a copy with whatever was learned.
    """
    started = time.monotonic()
    reference_argv = reference_command(reference) if reference else None
    suite = _private_copy(suite)
    results = run_suite(suite, candidate, stderr=stderr, masking=masking, jobs=jobs)
    confirmation_runs = 0
    if reference_argv and masking:
        results, confirmation_runs = _confirm(suite, results, reference_argv, stderr)
    scored = [r for r in results if not r.case.flaky]
    score = score_outcomes((r.case.class_id, r.agrees) for r in scored)
    report = Report(
        reference=reference or suite.reference,
        candidate=candidate,
        suite=suite,
        results=results,
        score=score,
        stderr=stderr,
        masking=masking,
        candidate_runs=len(results),
        reference_runs=suite.reference_runs + confirmation_runs,
        confirmation_runs=confirmation_runs,
    )
    groups: dict[str, list[CaseResult]] = {}
    for result in scored:
        if result.divergence is not None:
            groups.setdefault(result.divergence.signature, []).append(result)
    run = suite.run_config()
    clock_wait = float(suite.config.get("clock_wait", 0.0))
    cand_argv = list(resolve_command(candidate))
    ref_argv = reference_argv if minimize else None
    findings: dict[tuple[str, str], Finding] = {}
    spent = _Runs()
    shrinking = time.monotonic()
    for signature, group in sorted(groups.items()):
        group.sort(key=lambda r: (r.case.case.size(), r.case.id))
        class_ids = tuple(sorted({r.case.class_id for r in group}))
        for result in group[:per_signature]:
            assert result.divergence is not None
            shared = [m for m in suite.masks_for(result.case) if m.shared]
            if ref_argv is None:
                finding = Finding(
                    signature=signature,
                    case=result.case.case,
                    expected=result.case.expected,
                    actual=result.actual,
                    divergence=result.divergence,
                    masks=tuple(suite.masks_for(result.case)),
                    source_case=result.case.id,
                    class_ids=class_ids,
                    inputs_with_signature=len(group),
                    original_size=result.case.case.size(),
                    size=result.case.case.size(),
                    one_minimal=False,
                )
            else:
                test = _divergence_test(
                    ref_argv, cand_argv, signature, shared, run, stderr, masking, spent
                )
                if not test(result.case.case):
                    report.not_reproduced += 1  # agreed on a fresh pair of runs: no finding
                    continue
                shrunk: MinimizeResult = minimize_case(result.case.case, test, max_tests=max_tests)
                reproduced = _reproduce(
                    ref_argv,
                    cand_argv,
                    shrunk.case,
                    shared,
                    run,
                    stderr,
                    masking,
                    clock_wait,
                    spent,
                )
                expected, actual, found, masks = reproduced
                if found is None:
                    report.not_reproduced += 1
                    continue
                finding = Finding(
                    signature=signature,
                    case=shrunk.case,
                    expected=expected,
                    actual=actual,
                    divergence=found,
                    masks=tuple(masks),
                    source_case=result.case.id,
                    class_ids=class_ids,
                    inputs_with_signature=len(group),
                    original_size=shrunk.original_size,
                    size=shrunk.size,
                    one_minimal=shrunk.one_minimal,
                    minimize_tests=shrunk.tests,
                )
            findings.setdefault((finding.case.key(), signature), finding)
    report.findings = sorted(
        findings.values(), key=lambda f: (-f.inputs_with_signature, f.signature, f.size)
    )
    report.candidate_runs += spent.candidate
    report.reference_runs += spent.reference
    report.minimization_runs = spent.candidate + spent.reference
    report.minimization_seconds = time.monotonic() - shrinking if ref_argv else 0.0
    report.elapsed = time.monotonic() - started
    return report


def replay(
    suite: Suite | Path,
    candidate: str,
    *,
    reference: str | None = None,
    stderr: str = "exact",
    masking: bool = True,
    jobs: int = 1,
) -> Report:
    """Grade ``candidate`` against a saved suite; no generation, no reference needed."""
    loaded = Suite.load(suite) if isinstance(suite, Path) else suite
    return grade(loaded, candidate, reference=reference, stderr=stderr, masking=masking, jobs=jobs)


def compare(
    reference: str,
    candidate: str,
    *,
    spec: Path | None = None,
    seeds: Path | None = None,
    budget: int | None = 200,
    time_limit: float | None = None,
    seed: int = 0,
    strategy: str = "novelty",
    run: RunConfig | None = None,
    stderr: str = "exact",
    masking: bool = True,
    jobs: int = 1,
    use_help: bool = True,
    clock_wait: float = 1.1,
    only_seeds: bool = False,
    minimize: bool = True,
) -> Report:
    """Generate inputs from the reference, grade the candidate, minimize every divergence."""
    started = time.monotonic()
    suite = explore(
        reference,
        spec=spec,
        seeds=seeds,
        budget=budget,
        time_limit=time_limit,
        seed=seed,
        strategy=strategy,
        run=run,
        use_help=use_help,
        clock_wait=clock_wait,
        only_seeds=only_seeds,
    )
    report = grade(
        suite,
        candidate,
        reference=reference,
        stderr=stderr,
        masking=masking,
        jobs=jobs,
        minimize=minimize,
    )
    report.elapsed = time.monotonic() - started
    return report


def minimize(
    case: Case,
    reference: str,
    candidate: str,
    *,
    run: RunConfig | None = None,
    stderr: str = "exact",
    max_tests: int = 400,
    clock_wait: float = 1.1,
) -> Finding | None:
    """Shrink one failing input.  Returns ``None`` when the candidate agrees on ``case``."""
    run = run or RunConfig()
    ref_argv, cand_argv = reference_command(reference), list(resolve_command(candidate))
    spent = _Runs()
    _, _, found, masks = _reproduce(
        ref_argv, cand_argv, case, [], run, stderr, True, clock_wait, spent
    )
    if found is None:
        return None
    shared = [m for m in masks if m.shared]
    test = _divergence_test(ref_argv, cand_argv, found.signature, shared, run, stderr, True, spent)
    shrunk = minimize_case(case, test, max_tests=max_tests)
    expected, actual, final, masks = _reproduce(
        ref_argv, cand_argv, shrunk.case, shared, run, stderr, True, clock_wait, spent
    )
    if final is None:  # the shrunk input stopped reproducing: fall back to the original
        shrunk = MinimizeResult(case, case.size(), case.size(), shrunk.tests, False)
        expected, actual, final, masks = _reproduce(
            ref_argv, cand_argv, case, shared, run, stderr, True, clock_wait, spent
        )
        if final is None:
            return None
    return Finding(
        signature=final.signature,
        case=shrunk.case,
        expected=expected,
        actual=actual,
        divergence=final,
        masks=tuple(masks),
        source_case="input",
        class_ids=(),
        inputs_with_signature=1,
        original_size=shrunk.original_size,
        size=shrunk.size,
        one_minimal=shrunk.one_minimal,
        minimize_tests=shrunk.tests,
    )
