# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-30

### Added

- Observation model and runner: fresh scratch directory per run, fixed environment, time
  limit, output cap, process-group cleanup.
- Interface discovery from help text, a spec file (`docs/SPEC.md`) and seed inputs.
- Test-input generation from the grammar and structure-aware mutation for lines, delimited
  fields, CSV, JSON and key=value content.
- Novelty-guided exploration driven by reference behavior fingerprints, with a corpus,
  energy budgets and a share of grammar draws that follows the measured yield of each
  source; a feedback-free random baseline.
- Measured nondeterminism masks (timestamp, path, number, address-like token, unordered
  lines) learned from replicate reference runs and reported with their evidence; holes no
  wider than the measured values; further reference runs where two runs may have agreed by
  chance, during exploration and, for value-only divergences, during grading.
- Structural comparison with divergence signatures, delta-debugging minimization to
  one-minimal reproducers with normalized file names, content and operands, and regression
  suites that replay without the generator.
- Class-weighted scoring with bootstrap intervals, raw case agreement and grader-strength
  figures (behavior classes exercised, saturation curve).
- Commands `compare`, `explore`, `replay`, `minimize`, `bench`; text, JSON and JUnit output;
  a Python API with the same operations.
- Eight fixture programs (word count, line sort, column selection, JSON to CSV, CSV to
  JSON, date formatting, calculator, template renderer) with 91 planted-divergence variants
  and 10 independently written equivalent implementations, and the evaluation harness
  behind `behaves-like bench`.
- Spec keys `required` (flags) and `[tokens] lines` (whole example lines).
- Offline demo script `examples/demo.sh`.
- Evaluation results of `behaves-like bench --budget 400 --runs 3` under `bench/results`,
  and the same tables in the README; tests keep the README's quickstart output and tables
  identical to what the commands produce, the commands and options it names in step with
  the parser, and the keys of `docs/SCHEMA.md` in step with the files the tool writes.
- Help text for every argument of every command.
- The sentences of the text report are wrapped at 88 columns; lines that show data (a
  command, a reproducer, an observation, a mask) are printed whole.
- A time limit ends generation only after the first input has run, so a slow machine gets
  a small suite and never an empty one.
- The report says why entries with the same kind of difference stay separate when their
  minimized inputs differ.
- `docs/PAPER.md`, a short technical report; a test requires its numbers to be those of
  the committed results.
- The README states that a program's own name is compared like any other output, and what
  that means for a candidate under another file name.
- A results figure, `bench/results/detection.svg`, drawn from the committed results by
  `python3 -m behaves_like.figure`; a test fails when the figure is stale.
- Property tests run the same examples on every machine; a randomized run prints the seed
  that repeats it.
- Comparison of the installed `printf` implementations (GNU coreutils, dash, bash) with
  `examples/installed_printf.sh`; reports and regression suites under
  `bench/results/installed`.
- A result of `NOT GRADED` (exit status 2) when there are no inputs or the reference
  disagrees with itself on every input, instead of a score over zero inputs; an error
  (exit status 2) for a reference command that cannot be started and for limits that make
  no sense.
- Reports that are printable whatever bytes the programs write; a count of diverging
  inputs that did not diverge again during minimization (`not_reproduced`); exact counts
  of program runs, with confirmation and minimization runs listed separately.
- Further reference runs for the other inputs of a class in which one input varied in a
  way no mask explains, so that an input that agreed with itself by chance is not scored.
- A time budget (`--time`) is recorded in the suite and in the report.
- Content in the text report is shown so that it can be read back without ambiguity:
  backslash and double quote are escaped, invisible characters appear as their bytes.
- Exit status 2 for every internal error and for malformed suite and case files, which
  are checked when they are loaded; status 1 only ever means that the candidate diverges.
  The check covers what grading reads later: the stored run limits and environment and
  every mask pattern.
- An input file whose name the file system refuses (`.`, a trailing `/`, a name that is
  too long or lies below another input file) is left out of the run instead of ending the
  whole operation with an internal error.
- `docs/METHOD.md`: definitions, procedure, statistics, evaluation protocol and threats to
  validity.
- GitHub Actions workflow: ruff, mypy --strict, tests on Python 3.11 and 3.12, benchmark
  smoke run, JUnit report of a conformance run.
