"""Evaluation on the fixture programs under ``bench/programs``.

Each fixture has a reference utility, candidate variants with one planted divergence each,
and independently written equivalent implementations; ground truth is known by construction
(``manifest.json``).  The benchmark measures, for novelty-guided and for random generation:
how many planted divergences are detected within a given input budget, how many false
alarms the equivalent implementations raise with and without masking, how small the
minimized reproducers are, how wide the score intervals are, and how long it all takes.

Candidates are graded the way ``behaves-like compare`` grades them: against the suite, with
the reference at hand, so a divergence that consists only of values or line order is first
confirmed by further reference runs.  Minimization is left out of that step; reproducers
are measured separately on one suite per program.

Detection at budget ``b`` is read off the first ``b`` inputs of one run at the largest
budget.  The generator is sequential and does not look at the budget, so those are exactly
the inputs a budget-``b`` run produces.
"""

from __future__ import annotations

import datetime
import json
import os
import platform
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from behaves_like import __version__
from behaves_like.api import grade
from behaves_like.comparison import compare_observations
from behaves_like.discover import build_grammar
from behaves_like.exploration import STRATEGIES, ExploreConfig, explore_reference
from behaves_like.model import RunConfig
from behaves_like.score import saturation, score_outcomes
from behaves_like.suite import Suite

BENCH_SCHEMA = "behaves-like/bench/1"
GRID = (25, 50, 100, 200, 400, 800)


def _command(path: Path) -> str:
    return f"{sys.executable} {path}"


def _mean(values: list[float]) -> float | None:
    return round(statistics.fmean(values), 4) if values else None


def _evaluate_candidate(
    suite: Suite,
    candidate: dict[str, Any],
    directory: Path,
    reference: str,
    jobs: int,
    budgets: list[int],
) -> dict[str, Any]:
    command = _command(directory / candidate["path"])
    report = grade(suite, command, reference=reference, jobs=jobs, minimize=False)
    results = report.results
    failing = [i + 1 for i, r in enumerate(results) if not r.case.flaky and not r.agrees]
    raw_failing = sum(
        1
        for r in results
        if not r.case.flaky
        and compare_observations(r.case.expected, r.actual, masking=False) is not None
    )
    # what a replay without the reference reports: the suite's own masks, no confirmation runs
    unconfirmed = sum(
        1
        for stored, r in zip(suite.cases, results, strict=True)
        if not stored.flaky
        and compare_observations(stored.expected, r.actual, suite.masks_for(stored)) is not None
    )
    per_budget = {}
    for budget in budgets:
        scored = [r for r in results[:budget] if not r.case.flaky]
        score = score_outcomes((r.case.class_id, r.agrees) for r in scored)
        per_budget[str(budget)] = {
            "class_score": round(score.classes.value, 4),
            "class_width": round(score.classes.width, 4),
            "case_score": round(score.cases.value, 4),
            "case_width": round(score.cases.width, 4),
        }
    return {
        "id": candidate["id"],
        "truth": candidate["truth"],
        "category": candidate.get("category"),
        "subtlety": candidate.get("subtlety"),
        "first_failure": failing[0] if failing else None,
        "failing_inputs": len(failing),
        "failing_inputs_unmasked": raw_failing,
        "failing_inputs_unconfirmed": unconfirmed,
        "confirmation_runs": report.confirmation_runs,
        "budgets": per_budget,
    }


def _evaluate_program(
    manifest_path: Path, budget: int, runs: int, jobs: int, minimize: bool
) -> dict[str, Any]:
    directory = manifest_path.parent
    manifest = json.loads(manifest_path.read_text())
    reference = _command(directory / manifest["reference"])
    run = RunConfig(timeout=10.0)
    spec = directory / manifest["spec"] if manifest.get("spec") else None
    seeds = directory / manifest["seeds"] if manifest.get("seeds") else None
    grammar = build_grammar(reference, spec, seeds, run)
    budgets = [b for b in GRID if b < budget] + [budget]
    tasks = [(strategy, seed) for strategy in STRATEGIES for seed in range(runs)]

    def build(task: tuple[str, int]) -> tuple[Suite, float]:
        started = time.monotonic()
        config = ExploreConfig(budget=budget, seed=task[1], strategy=task[0], run=run)
        suite = explore_reference(reference, grammar, config)
        return suite, time.monotonic() - started

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        suites = list(pool.map(build, tasks))
    entries = []
    for (strategy, seed), (suite, seconds) in zip(tasks, suites, strict=True):
        started = time.monotonic()
        candidates = [
            _evaluate_candidate(suite, c, directory, reference, jobs, budgets)
            for c in manifest["candidates"]
        ]
        ids = [c.class_id for c in suite.cases]
        entries.append(
            {
                "strategy": strategy,
                "seed": seed,
                "inputs": len(suite.cases),
                "flaky_inputs": sum(1 for c in suite.cases if c.flaky),
                "classes": {str(b): len(set(ids[:b])) for b in budgets},
                "saturation": saturation(ids, 100),
                "masks": sorted({f"{m.kind} in {m.stream}" for _, m in suite.all_masks()}),
                "reference_runs": suite.reference_runs,
                "confirmation_runs": sum(c["confirmation_runs"] for c in candidates),
                "explore_seconds": round(seconds, 2),
                "replay_seconds": round(time.monotonic() - started, 2),
                "candidates": candidates,
            }
        )
    reproducers: list[dict[str, Any]] = []
    minimizing = {"seconds": 0.0, "runs": 0}
    if minimize:
        first = suites[0][0]  # novelty, seed 0

        def shrink(candidate: dict[str, Any]) -> tuple[list[dict[str, Any]], float, int]:
            command = _command(directory / candidate["path"])
            report = grade(first, command, reference=reference, per_signature=1)
            found = [
                {
                    "candidate": candidate["id"],
                    "signature": f.signature,
                    "original_size": f.original_size,
                    "size": f.size,
                    "tests": f.minimize_tests,
                    "one_minimal": f.one_minimal,
                    "reproducer": f.case.to_json(),
                }
                for f in report.findings
            ]
            return found, report.minimization_seconds, report.minimization_runs

        divergent = [c for c in manifest["candidates"] if c["truth"] == "divergent"]
        with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
            for found, seconds, spent in pool.map(shrink, divergent):
                reproducers += found
                minimizing["seconds"] += seconds
                minimizing["runs"] += spent
        minimizing["seconds"] = round(minimizing["seconds"], 1)
    return {
        "name": manifest["name"],
        "candidates": {
            "divergent": sum(1 for c in manifest["candidates"] if c["truth"] == "divergent"),
            "equivalent": sum(1 for c in manifest["candidates"] if c["truth"] == "equivalent"),
        },
        "nondeterminism": manifest.get("nondeterminism", []),
        "grammar": list(grammar.notes),
        "runs": entries,
        "reproducers": reproducers,
        "minimization": minimizing,
    }


def summarize(programs: list[dict[str, Any]], budgets: list[int]) -> dict[str, Any]:
    """Aggregate the per-run records into the tables shown in the README."""
    summary: dict[str, Any] = {"detection": {}, "detection_by_subtlety": {}, "classes": {}}
    for strategy in STRATEGIES:
        runs = [r for p in programs for r in p["runs"] if r["strategy"] == strategy]
        divergent = [c for r in runs for c in r["candidates"] if c["truth"] == "divergent"]
        summary["detection"][strategy] = {
            str(b): _mean(
                [
                    1.0 if c["first_failure"] is not None and c["first_failure"] <= b else 0.0
                    for c in divergent
                ]
            )
            for b in budgets
        }
        summary["detection_by_subtlety"][strategy] = {
            str(level): {
                "variants": len({(c["id"]) for c in divergent if c["subtlety"] == level}),
                "detected": _mean(
                    [
                        1.0 if c["first_failure"] is not None else 0.0
                        for c in divergent
                        if c["subtlety"] == level
                    ]
                ),
            }
            for level in (1, 2, 3)
        }
        summary.setdefault("detection_by_category", {})[strategy] = {
            category: {
                "variants": len({c["id"] for c in divergent if c["category"] == category}),
                "detected": _mean(
                    [
                        1.0 if c["first_failure"] is not None else 0.0
                        for c in divergent
                        if c["category"] == category
                    ]
                ),
            }
            for category in sorted({c["category"] for c in divergent})
        }
        summary.setdefault("detection_per_run", {})[strategy] = [
            _mean(
                [
                    1.0 if c["first_failure"] is not None else 0.0
                    for r in runs
                    if r["seed"] == seed
                    for c in r["candidates"]
                    if c["truth"] == "divergent"
                ]
            )
            for seed in sorted({r["seed"] for r in runs})
        ]
        summary["classes"][strategy] = {
            str(b): _mean([float(r["classes"][str(b)]) for r in runs]) for b in budgets
        }
        windows = max(len(r["saturation"]) for r in runs)
        summary.setdefault("saturation", {})[strategy] = [
            _mean([float(r["saturation"][i]) for r in runs if i < len(r["saturation"])])
            for i in range(windows)
        ]
    summary["programs"] = []
    for program in programs:
        row: dict[str, Any] = {"name": program["name"], "variants": program["candidates"]}
        for strategy in STRATEGIES:
            runs = [r for r in program["runs"] if r["strategy"] == strategy]
            row[strategy] = {
                "detected": _mean(
                    [
                        float(
                            sum(
                                1
                                for c in r["candidates"]
                                if c["truth"] == "divergent" and c["first_failure"] is not None
                            )
                        )
                        for r in runs
                    ]
                ),
                "classes": _mean([float(max(r["classes"].values())) for r in runs]),
                "equivalents_flagged": sum(
                    1
                    for r in runs
                    for c in r["candidates"]
                    if c["truth"] == "equivalent" and c["failing_inputs"] > 0
                ),
            }
        summary["programs"].append(row)
    summary["variants"] = _by_variant(programs)
    all_runs = [r for p in programs for r in p["runs"]]
    equivalent = [c for r in all_runs for c in r["candidates"] if c["truth"] == "equivalent"]
    summary["false_alarms"] = {
        "equivalent_gradings": len(equivalent),
        "flagged_with_masking": sum(1 for c in equivalent if c["failing_inputs"] > 0),
        "flagged_without_masking": sum(1 for c in equivalent if c["failing_inputs_unmasked"] > 0),
        "flagged_unconfirmed": sum(1 for c in equivalent if c["failing_inputs_unconfirmed"] > 0),
        "inputs_flagged_unconfirmed": sum(c["failing_inputs_unconfirmed"] for c in equivalent),
        "inputs_flagged_with_masking": sum(c["failing_inputs"] for c in equivalent),
        "inputs_flagged_without_masking": sum(c["failing_inputs_unmasked"] for c in equivalent),
        "inputs_graded": sum(
            r["inputs"] for r in all_runs for c in r["candidates"] if c["truth"] == "equivalent"
        ),
    }
    novelty = [r for r in all_runs if r["strategy"] == "novelty"]
    imperfect = [c for r in novelty for c in r["candidates"] if c["truth"] == "divergent"]
    summary["interval_width"] = {
        str(b): {
            "class": _mean(
                [
                    c["budgets"][str(b)]["class_width"]
                    for c in imperfect
                    if c["budgets"][str(b)]["class_score"] < 1.0
                ]
            ),
            "case": _mean(
                [
                    c["budgets"][str(b)]["case_width"]
                    for c in imperfect
                    if c["budgets"][str(b)]["case_score"] < 1.0
                ]
            ),
        }
        for b in budgets
    }
    reproducers = [f for p in programs for f in p["reproducers"]]
    if reproducers:
        summary["reproducers"] = {
            "count": len(reproducers),
            "variants": len(
                {(p["name"], f["candidate"]) for p in programs for f in p["reproducers"]}
            ),
            "median_original_size": statistics.median(f["original_size"] for f in reproducers),
            "median_size": statistics.median(f["size"] for f in reproducers),
            "max_size": max(f["size"] for f in reproducers),
            "one_minimal": sum(1 for f in reproducers if f["one_minimal"]),
            "median_tests": statistics.median(f["tests"] for f in reproducers),
        }
    reference_runs = sum(r["reference_runs"] + r["confirmation_runs"] for r in all_runs)
    candidate_runs = sum(r["inputs"] * len(r["candidates"]) for r in all_runs)
    seconds = sum(r["explore_seconds"] + r["replay_seconds"] for r in all_runs)
    summary["time"] = {
        "program_runs": reference_runs + candidate_runs,
        "explore_seconds": round(sum(r["explore_seconds"] for r in all_runs), 1),
        "replay_seconds": round(sum(r["replay_seconds"] for r in all_runs), 1),
        "minimize_seconds": round(sum(p["minimization"]["seconds"] for p in programs), 1),
        "minimize_runs": sum(p["minimization"]["runs"] for p in programs),
        "runs_per_second": round((reference_runs + candidate_runs) / seconds, 1)
        if seconds
        else None,
    }
    return summary


def _by_variant(programs: list[dict[str, Any]]) -> dict[str, Any]:
    """Per planted divergence: which strategy detected it in more of its runs, and which
    variants no run of either strategy detected."""
    rates: dict[tuple[str, str], dict[str, list[float]]] = {}
    for program in programs:
        for run in program["runs"]:
            for candidate in run["candidates"]:
                if candidate["truth"] != "divergent":
                    continue
                by_strategy = rates.setdefault((program["name"], candidate["id"]), {})
                found = candidate["first_failure"] is not None
                by_strategy.setdefault(run["strategy"], []).append(1.0 if found else 0.0)
    first, second = STRATEGIES
    means = {
        variant: {name: statistics.fmean(found) for name, found in by_strategy.items()}
        for variant, by_strategy in rates.items()
    }
    return {
        "total": len(means),
        f"{first}_more": sum(1 for m in means.values() if m.get(first, 0) > m.get(second, 0)),
        f"{second}_more": sum(1 for m in means.values() if m.get(second, 0) > m.get(first, 0)),
        "always_detected": sum(1 for m in means.values() if min(m.values()) == 1.0),
        "never_detected": sorted(
            f"{program}/{variant}"
            for (program, variant), m in means.items()
            if max(m.values()) == 0.0
        ),
    }


def _hardware() -> dict[str, Any]:
    """Processor model and memory size, where the system tells (Linux); None otherwise."""
    model = None
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                model = line.partition(":")[2].strip()
                break
    except OSError:
        pass
    try:
        memory = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)
    except (ValueError, OSError, AttributeError):
        memory = None
    return {"cpu_model": model, "memory_gib": memory}


def _fmt(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"{value:.3f}" if isinstance(value, float) else str(value)


def render_markdown(result: dict[str, Any]) -> str:
    """The evaluation tables, in the form pasted into the README."""
    config, summary, env = result["config"], result["summary"], result["environment"]
    budgets = [str(b) for b in config["budgets"]]
    lines = [
        f"Produced by `behaves-like bench --budget {config['budget']} --runs {config['runs']}`"
        f" on {env['date']} ({env['platform']}, {env['cpus']} CPUs"
        + (f" ({env['cpu_model']})" if env.get("cpu_model") else "")
        + (f", {env['memory_gib']} GiB RAM" if env.get("memory_gib") else "")
        + f", Python {env['python']}, behaves-like {env['version']}).",
        "",
        "Fixture programs: "
        + ", ".join(
            f"{p['name']} ({p['candidates']['divergent']} divergent, "
            f"{p['candidates']['equivalent']} equivalent)"
            for p in result["programs"]
        )
        + ".",
        "",
        "Share of planted divergences detected within an input budget "
        f"(mean over variants and {config['runs']} runs):",
        "",
        "| strategy | " + " | ".join(budgets) + " |",
        "|---|" + "---|" * len(budgets),
    ]
    for strategy in STRATEGIES:
        row = [_fmt(summary["detection"][strategy][b]) for b in budgets]
        lines.append(f"| {strategy} | " + " | ".join(row) + " |")
    lines += [
        "",
        f"Detected at budget {budgets[-1]}, by subtlety of the planted divergence:",
        "",
        "| strategy | subtlety 1 | subtlety 2 | subtlety 3 |",
        "|---|---|---|---|",
    ]
    for strategy in STRATEGIES:
        levels = summary["detection_by_subtlety"][strategy]
        row = [f"{_fmt(levels[k]['detected'])} ({levels[k]['variants']} variants)" for k in "123"]
        lines.append(f"| {strategy} | " + " | ".join(row) + " |")
    lines += [
        "",
        "Behavior classes exercised (mean over programs and runs):",
        "",
        "| strategy | " + " | ".join(budgets) + " |",
        "|---|" + "---|" * len(budgets),
    ]
    for strategy in STRATEGIES:
        row = [_fmt(summary["classes"][strategy][b]) for b in budgets]
        lines.append(f"| {strategy} | " + " | ".join(row) + " |")
    categories = summary["detection_by_category"]
    lines += [
        "",
        f"Detected at budget {budgets[-1]}, by category of the planted divergence:",
        "",
        "| category | variants | " + " | ".join(STRATEGIES) + " |",
        "|---|---|" + "---|" * len(STRATEGIES),
    ]
    for category, entry in categories[STRATEGIES[0]].items():
        row = [_fmt(categories[strategy][category]["detected"]) for strategy in STRATEGIES]
        lines.append(f"| {category} | {entry['variants']} | " + " | ".join(row) + " |")
    spread = "; ".join(
        f"{strategy} " + ", ".join(_fmt(v) for v in summary["detection_per_run"][strategy])
        for strategy in STRATEGIES
    )
    variants = summary["variants"]
    first, second = STRATEGIES
    missed = ", ".join(variants["never_detected"]) or "none"
    lines += [
        "",
        f"Detection at budget {budgets[-1]} in each run (all programs): {spread}.",
        "",
        f"Of {variants['total']} planted divergences, {variants['always_detected']} were "
        f"detected in every run of both strategies; {variants[first + '_more']} were detected "
        f"in more runs by {first} than by {second} and {variants[second + '_more']} in more "
        f"runs by {second}. Detected in no run of either strategy: {missed}.",
    ]
    windows = len(summary["saturation"][STRATEGIES[0]])
    spans = [f"{i * 100 + 1}-{min((i + 1) * 100, config['budget'])}" for i in range(windows)]
    lines += [
        "",
        "New behavior classes per hundred inputs (saturation; mean over programs and runs):",
        "",
        "| strategy | " + " | ".join(spans) + " |",
        "|---|" + "---|" * len(spans),
    ]
    for strategy in STRATEGIES:
        row = [_fmt(value) for value in summary["saturation"][strategy]]
        lines.append(f"| {strategy} | " + " | ".join(row) + " |")
    lines += [
        "",
        f"Per program at budget {budgets[-1]} (mean over {config['runs']} runs): planted "
        "divergences detected and behavior classes exercised.",
        "",
        "| program | variants | detected, novelty | detected, random | classes, novelty "
        "| classes, random |",
        "|---|---|---|---|---|---|",
    ]
    for program in summary["programs"]:
        lines.append(
            f"| {program['name']} | {program['variants']['divergent']} | "
            + " | ".join(_fmt(program[st]["detected"]) for st in STRATEGIES)
            + " | "
            + " | ".join(_fmt(program[st]["classes"]) for st in STRATEGIES)
            + " |"
        )
    alarms = summary["false_alarms"]
    lines += [
        "",
        f"False alarms on equivalent implementations ({alarms['equivalent_gradings']} gradings, "
        f"{alarms['inputs_graded']} inputs):",
        "",
        "| comparison | gradings flagged | inputs flagged |",
        "|---|---|---|",
        f"| learned masks and confirmation runs (`compare`) | "
        f"{alarms['flagged_with_masking']} | {alarms['inputs_flagged_with_masking']} |",
        f"| learned masks only (`replay` without `--reference`) | "
        f"{alarms['flagged_unconfirmed']} | {alarms['inputs_flagged_unconfirmed']} |",
        f"| raw output, no masks (`--no-mask`) | {alarms['flagged_without_masking']} | "
        f"{alarms['inputs_flagged_without_masking']} |",
        "",
        "Mean width of the 95 % bootstrap interval for divergent candidates "
        "(novelty strategy; candidates with a perfect score at that budget are left out, "
        "their interval has width 0):",
        "",
        "| interval | " + " | ".join(budgets) + " |",
        "|---|" + "---|" * len(budgets),
        "| class score | "
        + " | ".join(_fmt(summary["interval_width"][b]["class"]) for b in budgets)
        + " |",
        "| case agreement | "
        + " | ".join(_fmt(summary["interval_width"][b]["case"]) for b in budgets)
        + " |",
    ]
    if "reproducers" in summary:
        rep = summary["reproducers"]
        lines += [
            "",
            f"Minimized reproducers (novelty, seed 0, budget {budgets[-1]}): {rep['count']} "
            f"findings for {rep['variants']} variants after deduplication; "
            f"median size {_fmt(rep['median_size'])} units, from a median of "
            f"{_fmt(rep['median_original_size'])} before shrinking; largest {rep['max_size']}; "
            f"{rep['one_minimal']} of {rep['count']} one-minimal; median "
            f"{_fmt(rep['median_tests'])} predicate tests each.",
        ]
    timing = summary["time"]
    lines += [
        "",
        f"Run time: {timing['program_runs']} program runs for exploration and grading "
        f"(exploration {timing['explore_seconds']} s, grading {timing['replay_seconds']} s; "
        f"{_fmt(timing['runs_per_second'])} runs per second), {timing['minimize_runs']} more "
        f"for minimization ({timing['minimize_seconds']} s). The seconds are summed over "
        f"tasks that ran {config['jobs']} at a time; the whole benchmark took "
        f"{result['elapsed_seconds']} s of wall-clock time.",
    ]
    return "\n".join(lines) + "\n"


def run_bench(
    programs: Path,
    only: list[str] | None = None,
    budget: int = 400,
    runs: int = 3,
    jobs: int = 3,
    smoke: bool = False,
    out: Path | None = None,
) -> int:
    """Run the evaluation, print the tables, and write results.json / RESULTS.md."""
    if smoke:
        budget, runs = min(budget, 60), 1
    manifests = sorted(programs.glob("*/manifest.json"))
    if only:
        manifests = [m for m in manifests if m.parent.name in only]
    if not manifests:
        print(f"behaves-like: no fixture programs found under {programs}", file=sys.stderr)
        return 2
    started = time.monotonic()
    evaluated = []
    for manifest in manifests:
        print(f"bench: {manifest.parent.name} ...", file=sys.stderr, flush=True)
        evaluated.append(_evaluate_program(manifest, budget, runs, jobs, minimize=not smoke))
    budgets = [b for b in GRID if b < budget] + [budget]
    result = {
        "schema": BENCH_SCHEMA,
        "config": {
            "budget": budget,
            "runs": runs,
            "jobs": jobs,
            "smoke": smoke,
            "budgets": budgets,
        },
        "environment": {
            "date": datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d"),
            "platform": platform.platform(),
            "cpus": os.cpu_count(),
            **_hardware(),
            "python": platform.python_version(),
            "version": __version__,
        },
        "summary": summarize(evaluated, budgets),
        "programs": evaluated,
        "elapsed_seconds": round(time.monotonic() - started, 1),
    }
    markdown = render_markdown(result)
    sys.stdout.write(markdown)
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        stem = "smoke" if smoke else "results"
        (out / f"{stem}.json").write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
        (out / f"{stem}.md").write_text(markdown)
        print(f"wrote {out}/{stem}.json and {out}/{stem}.md", file=sys.stderr)
    return 0
