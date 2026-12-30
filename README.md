# behaves-like

A conformance-testing instrument for command-line programs. Given a reference command and
a candidate command, it runs both on the same test inputs, compares what they print and
write, shrinks every difference to a minimal reproducer, and reports a score by behavior
class.

It treats both programs as opaque: it only runs commands and reads their output.

## Status

Work in progress. This revision contains the observation model, structural comparison,
measured nondeterminism masking, test-input generation, minimization, scoring, saved
suites and the command line, with two fixture programs. The evaluation, the remaining
fixture programs and the full documentation follow; see the roadmap below.

## Install

Python 3.11 or later; no runtime dependencies.

```bash
python3 -m pip install -e ".[dev]"
```

## Try it

Compare a reference line sorter with a variant that ignores `-r` for numeric sorts, using
only the hand-written seed inputs:

```bash
behaves-like compare \
  --reference "python3 bench/programs/linesort/reference.py" \
  --candidate "python3 bench/programs/linesort/variants/v1_numeric_ignores_reverse.py" \
  --spec bench/programs/linesort/spec.toml \
  --seeds bench/programs/linesort/seeds \
  --only-seeds
```

Output of that command (the timing values in the mask line differ from run to run):

```text
behaves-like 0.1.0
reference: python3 bench/programs/linesort/reference.py
candidate: python3 bench/programs/linesort/variants/v1_numeric_ignores_reverse.py

inputs: 8 (8 scored, 0 flaky)   behavior classes: 8   runs: 57 reference, 28 candidate
new classes per 100 inputs: 8
masks learned from reference runs: 1 (<type> is masked; {type} is any value of that type, compared as is)
  number in stderr: 'linesort: sorted {number} lines in <number> ms' (differing values seen: '0.025', '0.027')
    applies to 1: k008

score
  classes agreeing: 7/8 = 0.875  (95% bootstrap interval 0.625-1.000)
  inputs agreeing:  7/8 = 0.875  (95% bootstrap interval 0.625-1.000)

divergences: 1 distinct
[1] stdout:line-order
    seen on 1 input(s) in class(es) k001
    reproducer (9 units, from 18, one-minimal): args=["-n", "-r"] stdin="0\n\n"
    stdout [line-order] line 1: expected "0", got ""
    expected: exit:0 stdout="0\n\n"
    actual:   exit:0 stdout="\n0\n"

result: DIVERGES
wrote suite.json, report.txt, report.json, regression.suite.json to behaves-like-out/
```

The exit status is 0 when the candidate agrees on every behavior class, 1 when it
diverges, 2 on usage or internal errors.

Drop `--only-seeds` to let the tool generate inputs (`--budget N`, default 200).

## Commands

| command | purpose |
|---|---|
| `behaves-like compare --reference CMD --candidate CMD` | generate inputs, compare, minimize, report |
| `behaves-like explore --reference CMD -o suite.json` | build a suite from the reference alone |
| `behaves-like replay SUITE --candidate CMD` | grade a candidate against a saved suite |
| `behaves-like minimize CASE --reference CMD --candidate CMD` | shrink one failing input |
| `behaves-like bench` | run the evaluation on the fixture programs |

`--format text|json|junit` selects the report format. The same operations are available
from Python: `behaves_like.compare`, `explore`, `replay`, `grade`, `minimize`.

## Documentation

- [docs/DESIGN.md](docs/DESIGN.md): decisions and trade-offs
- [docs/SPEC.md](docs/SPEC.md): the spec file format
- [docs/SCHEMA.md](docs/SCHEMA.md): the JSON report and suite formats

## Roadmap

- Remaining fixture programs (column selection, CSV and JSON conversion, date formatting,
  calculator, template renderer) with planted divergences and equivalent controls
- Evaluation with committed results: detection rate against budget for novelty-guided and
  random generation, false alarms with and without masking, reproducer sizes, interval
  widths, run time
- Offline demo script
- Hardening tests for binary output, very large output, terminal reads, timeouts, leftover
  child processes and flaky references
- Full README with the evaluation tables

## License

MIT, see [LICENSE](LICENSE).
