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
  one-minimal reproducers with normalized file names and characters, and regression suites
  that replay without the generator.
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
