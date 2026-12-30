"""Command line: compare, explore, replay, minimize, bench.

Exit status: 0 when the candidate agrees on every behavior class, 1 when divergences exist,
2 on usage or internal errors.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path

from behaves_like import __version__, api
from behaves_like.comparison import STDERR_MODES
from behaves_like.exploration import STRATEGIES
from behaves_like.model import Case, RunConfig
from behaves_like.report import FORMATS, not_graded, render, wrapped
from behaves_like.suite import Suite

EXIT_AGREE, EXIT_DIVERGE, EXIT_ERROR = 0, 1, 2


def _positive_int(text: str) -> int:
    if not text.isascii() or not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"must be a whole number of 1 or more, got {text!r}")
    return int(text)


def _number(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"must be a number, got {text!r}")
    return value


def _positive(text: str) -> float:
    value = _number(text)
    if value <= 0:
        raise argparse.ArgumentTypeError(f"must be more than 0, got {text!r}")
    return value


def _not_negative(text: str) -> float:
    value = _number(text)
    if value < 0:
        raise argparse.ArgumentTypeError(f"must be 0 or more, got {text!r}")
    return value


def _run_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("run limits")
    group.add_argument(
        "--timeout",
        type=_positive,
        default=5.0,
        metavar="SECONDS",
        help="wall-clock limit per run (default: 5)",
    )
    group.add_argument(
        "--max-output",
        type=_positive_int,
        default=1 << 20,
        metavar="BYTES",
        help="bytes kept per output stream; a run exceeding it is stopped (default: 1048576)",
    )


def _generation_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("test-input generation")
    group.add_argument(
        "--spec",
        type=Path,
        metavar="FILE",
        help="spec file describing the interface (docs/SPEC.md)",
    )
    group.add_argument("--seeds", type=Path, metavar="DIR", help="directory of seed inputs")
    limit = group.add_mutually_exclusive_group()
    limit.add_argument(
        "--budget",
        type=_positive_int,
        default=None,
        metavar="N",
        help="number of distinct inputs to run (default: 200)",
    )
    limit.add_argument(
        "--time",
        type=_positive,
        default=None,
        metavar="SECONDS",
        help="generate inputs for this long instead of a fixed number",
    )
    group.add_argument(
        "--seed",
        type=int,
        default=0,
        metavar="N",
        help="random seed; same seed and budget give the same suite (default: 0)",
    )
    group.add_argument(
        "--strategy",
        choices=STRATEGIES,
        default="novelty",
        help="novelty-guided generation or the feedback-free random baseline",
    )
    group.add_argument(
        "--only-seeds", action="store_true", help="run only the seed inputs, generate nothing"
    )
    group.add_argument(
        "--no-help",
        action="store_true",
        help="do not run the reference with --help to discover its interface",
    )
    group.add_argument(
        "--clock-wait",
        type=_not_negative,
        default=1.1,
        metavar="SECONDS",
        help="when reference output contains a date or time, wait this long before the "
        "second reference run so that the clock differs (default: 1.1; 0 disables)",
    )


def _grading_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("comparison")
    group.add_argument(
        "--stderr",
        choices=STDERR_MODES,
        default="exact",
        help="how stderr is compared (default: exact)",
    )
    group.add_argument(
        "--no-mask", action="store_true", help="compare raw output without the learned masks"
    )
    group.add_argument(
        "--jobs",
        type=_positive_int,
        default=1,
        metavar="N",
        help="candidate runs in parallel (default: 1)",
    )
    group.add_argument(
        "--format",
        choices=FORMATS,
        default="text",
        dest="fmt",
        help="report format on stdout (default: text)",
    )


REFERENCE_HELP = (
    'the reference command as one string, for example "python3 ref.py"; '
    "what it does is the specification"
)
CANDIDATE_HELP = "the candidate command as one string; it is run on the same inputs"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="behaves-like",
        description="Run a reference command and a candidate command on the same generated "
        "test inputs and compare what they print and write.",
    )
    parser.add_argument("--version", action="version", version=f"behaves-like {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    compare = sub.add_parser("compare", help="generate inputs, compare candidate with reference")
    compare.add_argument("--reference", required=True, metavar="CMD", help=REFERENCE_HELP)
    compare.add_argument("--candidate", required=True, metavar="CMD", help=CANDIDATE_HELP)
    _generation_options(compare)
    _grading_options(compare)
    _run_options(compare)
    compare.add_argument(
        "--no-minimize", action="store_true", help="report failing inputs without shrinking them"
    )
    compare.add_argument(
        "--out",
        type=Path,
        default=Path("behaves-like-out"),
        metavar="DIR",
        help="directory for suite.json, report.txt, report.json and "
        "regression.suite.json (default: behaves-like-out)",
    )
    compare.add_argument("--no-out", action="store_true", help="write no files")

    explore = sub.add_parser("explore", help="learn grammar, masks and classes; write a suite")
    explore.add_argument("--reference", required=True, metavar="CMD", help=REFERENCE_HELP)
    _generation_options(explore)
    _run_options(explore)
    explore.add_argument(
        "-o",
        "--out",
        type=Path,
        default=Path("suite.json"),
        metavar="FILE",
        help="where to write the suite (default: suite.json)",
    )

    replay = sub.add_parser("replay", help="re-run a saved suite against a candidate")
    replay.add_argument(
        "suite", type=Path, metavar="SUITE", help="suite file written by explore or compare"
    )
    replay.add_argument("--candidate", required=True, metavar="CMD", help=CANDIDATE_HELP)
    replay.add_argument(
        "--reference",
        metavar="CMD",
        help="when given, a difference in values only is checked against further runs of "
        "this reference, and divergences are minimized",
    )
    _grading_options(replay)

    minimize = sub.add_parser("minimize", help="shrink one failing case")
    minimize.add_argument(
        "case",
        type=Path,
        metavar="CASE",
        help='JSON file: {"args": [...], "stdin": "...", "files": {...}}',
    )
    minimize.add_argument("--reference", required=True, metavar="CMD", help=REFERENCE_HELP)
    minimize.add_argument("--candidate", required=True, metavar="CMD", help=CANDIDATE_HELP)
    minimize.add_argument(
        "--stderr",
        choices=STDERR_MODES,
        default="exact",
        help="how stderr is compared (default: exact)",
    )
    minimize.add_argument(
        "-o", "--out", type=Path, metavar="FILE", help="write the minimized case here as JSON"
    )
    _run_options(minimize)

    bench = sub.add_parser("bench", help="run the evaluation on the fixture programs")
    bench.add_argument(
        "--programs",
        type=Path,
        default=Path("bench/programs"),
        metavar="DIR",
        help="directory of fixture programs, one subdirectory with a manifest.json each "
        "(default: bench/programs)",
    )
    bench.add_argument(
        "--only",
        action="append",
        default=None,
        metavar="NAME",
        help="restrict to this fixture program (repeatable)",
    )
    bench.add_argument(
        "--budget",
        type=_positive_int,
        default=400,
        metavar="N",
        help="largest input budget (default: 400)",
    )
    bench.add_argument(
        "--runs",
        type=_positive_int,
        default=3,
        metavar="K",
        help="independent runs (seeds) per strategy (default: 3)",
    )
    bench.add_argument(
        "--jobs",
        type=_positive_int,
        default=3,
        metavar="N",
        help="suites, candidate runs and minimizations in parallel (default: 3)",
    )
    bench.add_argument(
        "--smoke", action="store_true", help="small fast run: budget 60, one seed, no minimization"
    )
    bench.add_argument(
        "--out",
        type=Path,
        default=Path("bench/results"),
        metavar="DIR",
        help="directory for results.json and results.md, or smoke.json and smoke.md with "
        "--smoke (default: bench/results)",
    )
    return parser


def _run_config(args: argparse.Namespace) -> RunConfig:
    return RunConfig(timeout=args.timeout, max_output=args.max_output)


def _budget(args: argparse.Namespace) -> int | None:
    """The number of inputs to run; None with --time, which then alone ends the generation."""
    if args.budget is not None:
        return int(args.budget)
    return None if args.time is not None else 200


def _load_case(path: Path) -> Case:
    try:
        data = json.loads(path.read_text())
    except ValueError as exc:
        raise ValueError(f"{path}: not valid JSON ({exc})") from None
    if isinstance(data, dict):
        for key in ("reproducer", "input"):
            if isinstance(data.get(key), dict):
                data = data[key]
                break
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object describing a case")
    try:
        return Case.from_json(data)
    except ValueError as exc:
        raise ValueError(f"{path}: not a valid case: {exc}") from None


def _verdict(report: api.Report) -> int:
    """Exit status for a report: 0 agrees, 1 diverges, 2 when nothing could be graded."""
    if not report.graded:
        print(f"behaves-like: {not_graded(report)}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_AGREE if report.agrees else EXIT_DIVERGE


def _cmd_compare(args: argparse.Namespace) -> int:
    if not args.no_out and args.out.exists() and not args.out.is_dir():
        raise ValueError(f"{args.out}: output directory expected, but this is a file")
    report = api.compare(
        args.reference,
        args.candidate,
        spec=args.spec,
        seeds=args.seeds,
        budget=_budget(args),
        time_limit=args.time,
        seed=args.seed,
        strategy=args.strategy,
        run=_run_config(args),
        stderr=args.stderr,
        masking=not args.no_mask,
        jobs=args.jobs,
        use_help=not args.no_help,
        clock_wait=args.clock_wait,
        only_seeds=args.only_seeds,
        minimize=not args.no_minimize,
    )
    sys.stdout.write(render(report, args.fmt))
    if not args.no_out:
        out: Path = args.out
        out.mkdir(parents=True, exist_ok=True)
        report.suite.save(out / "suite.json")
        (out / "report.txt").write_text(render(report, "text"))
        (out / "report.json").write_text(render(report, "json"))
        written = ["suite.json", "report.txt", "report.json"]
        if report.findings:
            report.regression_suite().save(out / "regression.suite.json")
            written.append("regression.suite.json")
        print(f"wrote {', '.join(written)} to {out}/", file=sys.stderr)
    return _verdict(report)


def _cmd_explore(args: argparse.Namespace) -> int:
    suite = api.explore(
        args.reference,
        spec=args.spec,
        seeds=args.seeds,
        budget=_budget(args),
        time_limit=args.time,
        seed=args.seed,
        strategy=args.strategy,
        run=_run_config(args),
        use_help=not args.no_help,
        clock_wait=args.clock_wait,
        only_seeds=args.only_seeds,
    )
    suite.save(args.out)
    masks = suite.all_masks()
    flaky = sum(1 for c in suite.cases if c.flaky)
    print(f"reference: {suite.reference}")
    for note in suite.grammar.get("notes", []):
        print(f"grammar: {note}")
    print(
        f"inputs: {len(suite.cases)} ({flaky} flaky)   behavior classes: {len(suite.classes)}   "
        f"reference runs: {suite.reference_runs}"
    )
    print(f"masks: {len(masks)}")
    for scope, mask in masks[:20]:
        print(f"  {scope}: {mask.describe()}")
    for note in suite.notes:
        print("\n".join(wrapped(f"note: {note}", "      ")))
    print(f"wrote {args.out}")
    return EXIT_AGREE


def _cmd_replay(args: argparse.Namespace) -> int:
    report = api.replay(
        Suite.load(args.suite),
        args.candidate,
        reference=args.reference,
        stderr=args.stderr,
        masking=not args.no_mask,
        jobs=args.jobs,
    )
    sys.stdout.write(render(report, args.fmt))
    return _verdict(report)


def _cmd_minimize(args: argparse.Namespace) -> int:
    case = _load_case(args.case)
    finding = api.minimize(
        case, args.reference, args.candidate, run=_run_config(args), stderr=args.stderr
    )
    if finding is None:
        print("no divergence: the candidate agrees with the reference on this case")
        return EXIT_AGREE
    minimal = "one-minimal" if finding.one_minimal else "test budget exhausted, not one-minimal"
    print(f"divergence: {finding.signature}")
    print(
        f"size: {finding.original_size} -> {finding.size} units "
        f"({finding.minimize_tests} tests, {minimal})"
    )
    print(finding.divergence.describe())
    print(json.dumps(finding.case.to_json(), indent=1, sort_keys=True))
    if args.out is not None:
        args.out.write_text(json.dumps(finding.case.to_json(), indent=1, sort_keys=True) + "\n")
        print(f"wrote {args.out}", file=sys.stderr)
    return EXIT_DIVERGE


def _cmd_bench(args: argparse.Namespace) -> int:
    from behaves_like.benchmark import run_bench

    return run_bench(
        programs=args.programs,
        only=args.only,
        budget=args.budget,
        runs=args.runs,
        jobs=args.jobs,
        smoke=args.smoke,
        out=args.out,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "compare": _cmd_compare,
        "explore": _cmd_explore,
        "replay": _cmd_replay,
        "minimize": _cmd_minimize,
        "bench": _cmd_bench,
    }
    try:
        return handlers[args.command](args)
    except KeyboardInterrupt:
        print("behaves-like: interrupted", file=sys.stderr)
        return EXIT_ERROR
    except (OSError, ValueError) as exc:
        print(f"behaves-like: error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except Exception as exc:
        # Status 1 means "the candidate diverges".  A defect of the tool must not look like
        # one, so nothing is left to the interpreter's default status for a traceback.
        traceback.print_exc()
        print(f"behaves-like: internal error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
