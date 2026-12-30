# behaves-like

`behaves-like` answers one question about two command-line programs: does the candidate
behave like the reference? It runs both on the same generated test inputs, compares what
they print and write, hides only the run-to-run variation it has measured on the
reference, shrinks every difference to a minimal reproducer, and reports the share of the
reference's behavior classes on which the candidate agrees.

Both programs are opaque to it. It only runs commands and reads their output.

An example from this repository: a word counter with one planted difference passes every
hand-written example input of its fixture. Generated inputs find the difference and reduce
it to a one-byte file. This is the end of the report (the commands and the full output are
in the [quickstart](#quickstart)):

<!-- excerpt: generated -->
```text
score
  classes agreeing: 30/33 = 0.909  (95% bootstrap interval 0.788-1.000)
  inputs agreeing:  77/80 = 0.963  (95% bootstrap interval 0.912-1.000)

divergences: 1 distinct
[1] stdout:content
    seen on 3 input(s) in 3 class(es): k003 k004 k005
    reproducer (5 units, from 90, one-minimal): args=["a"] file a="a"
    stdout [content] line 1: expected "0 1 1 a", got "1 1 1 a"
```

How well this works is measured on fixture programs with planted divergences. The tables,
with the weak results next to the good ones, are under [Evaluation](#evaluation); the
figure shows the first of them.

![Line chart: share of planted divergences detected within 25, 50, 100, 200 and 400 generated inputs, one line for novelty-guided and one for random generation; the two lines stay close together at every budget.](bench/results/detection.svg)

## The problem

A program that is meant to replace another one (a port, a rewrite, a faster
implementation, the work of a coding agent) is usually checked against a few example
inputs. A few examples exercise a few behaviors, so a replacement that is wrong on an
unterminated last line, an empty input or an unreadable file passes, and nothing says
how much of the reference's behavior the examples covered. behaves-like uses the reference
program itself as the specification: it generates inputs, groups them by the kind of
behavior the reference shows, compares the candidate on all of them, and reports how many
kinds of behavior were exercised, on what share of them the candidate agrees, and the
smallest input that shows each difference.

A concrete case from this repository:
`bench/programs/wordcount/variants/v6_counts_unterminated_line.py` is a word counter that
counts a last line without a newline as a line, where the reference counts newline
characters. Every hand-written example input of that fixture ends in a newline, so the
variant passes all of them (first command of the quickstart). Generated inputs find the
difference and reduce it to a one-byte file (second command).

This matters wherever "passes the tests" stands in for "does the same thing", and most of
all when the author of the replacement can see the tests. Two texts on why graders for
large software tasks need to be harder to satisfy than a fixed test set:
[The upcoming GPT-3 moment for RL](https://www.mechanize.work/blog/the-upcoming-gpt-3-moment-for-rl/)
and
[What it takes for coding agents to complete large software tasks](https://factory.com/news/what-it-takes-for-coding-agents-to-complete-large-software-tasks).

## How it works

```
  spec file    reference --help    seed inputs
      |               |                 |
      +---------------+-----------------+
                      v
               input grammar
                      |
                      v
   +--> generate or mutate an input <-----------------------------+
   |                  |                                           |
   |                  v                                           |
   |   run the REFERENCE at least twice             new class: keep the input
   |   (fresh scratch directory per run,            as a parent for mutation
   |    different directory names, clock moved)                   |
   |                  |                                           |
   |                  v                                           |
   |   observation: status, stdout, stderr, files written         |
   |          |                         |                         |
   |          v                         v                         |
   |   runs differ?              fingerprint of the --------------+
   |   typed mask with           behavior -> behavior class
   |   the evidence, or
   |   input marked flaky
   |          |
   +----------+   until the input budget is used
                      |
                      v
        suite: inputs, expected behavior, classes, masks
                      |
                      v
   run the CANDIDATE once per input; compare under the masks
                      |
        +-------------+----------------------+
        v                                    v
   diverging inputs, grouped by         score: share of classes with full
   kind of difference (signature)       agreement, share of inputs, bootstrap
        |                               intervals, classes exercised,
        v                               new classes per 100 inputs
   delta debugging to a one-minimal
   reproducer per signature
        |
        v
   report (text, JSON, JUnit) and a regression suite that replays
   without the generator and without the reference
```

1. **Interface discovery.** A grammar of the command line and of the input formats is
   built from an optional spec file, the reference's `--help` output and seed inputs.
2. **Test-input generation.** Inputs are drawn from the grammar or made by structure-aware
   mutation of earlier inputs (lines, delimited fields, CSV, JSON, key=value). With the
   `novelty` strategy, an input that makes the reference behave in a new way becomes a
   parent for mutation, and the split between fresh draws and mutants follows what each
   has found recently. The `random` strategy uses the same generator without feedback and
   is the baseline in the evaluation.
3. **Observation.** Each run happens in a fresh scratch directory with a fixed environment,
   a time limit and an output cap. What is observed: exit status, stdout, stderr, and the
   files created, changed or deleted, with content and mode.
4. **Measured masking.** Every input is run on the reference at least twice, under
   differently named scratch directories, with different process ids and, when the output
   contains a date or time, more than a second apart. Where the runs differ, a typed mask
   (timestamp, path, number, address-like token, unordered lines) is recorded with the
   differing values as evidence and applied to both sides. Nothing is masked without
   evidence. Variation that no mask type explains marks the input as flaky; it is reported
   and not scored.
5. **Comparison.** Structural, per aspect: status, stdout, stderr, files. Each difference
   has a kind (`final-newline`, `line-order`, `whitespace`, `case`, `line-count`,
   `content`, ...); the set of kinds is the signature of a divergence.
6. **Minimization.** Delta debugging over arguments, files, lines and characters shrinks a
   failing input while the same signature persists, then replaces leftover names and
   characters by fixed ones, so that equal defects end in equal reproducers and are
   reported once.
7. **Score.** The headline is the share of behavior classes on which the candidate agrees
   on every input of the class. It does not move when near-duplicate inputs are added.
   The share of agreeing inputs is reported next to it, each with a bootstrap interval,
   plus the number of classes exercised and the new classes per hundred inputs, which say
   how strong the test was.

## Quickstart

Python 3.11 or later on a POSIX system; developed and tested on Linux. There are no
runtime dependencies.

```bash
git clone https://github.com/raj200501/behaves-like.git
cd behaves-like
python3 -m venv .venv && . .venv/bin/activate
python3 -m pip install -e .
```

First the thin test set: only the hand-written example inputs of the word-count fixture.

<!-- command: seeds -->
```bash
behaves-like compare \
  --reference "python3 bench/programs/wordcount/reference.py" \
  --candidate \
    "python3 bench/programs/wordcount/variants/v6_counts_unterminated_line.py" \
  --spec bench/programs/wordcount/spec.toml \
  --seeds bench/programs/wordcount/seeds \
  --only-seeds
```

<!-- output: seeds -->
```text
behaves-like 0.1.0
reference: python3 bench/programs/wordcount/reference.py
candidate: python3 bench/programs/wordcount/variants/v6_counts_unterminated_line.py

inputs: 8 (8 scored, 0 flaky)   behavior classes: 8
runs: 16 reference, 8 candidate
new classes per 100 inputs: 8
masks learned from reference runs: none (reference output was stable)

score
  classes agreeing: 8/8 = 1.000  (95% bootstrap interval 1.000-1.000)
  inputs agreeing:  8/8 = 1.000  (95% bootstrap interval 1.000-1.000)
  no disagreement seen; with 8 classes that is compatible with up to 31.2% of classes
  disagreeing (95% bound)

result: AGREES on every behavior class exercised
```

The variant passes, and the last score line says how little that proves. Now with 80
generated inputs:

<!-- command: generated -->
```bash
behaves-like compare \
  --reference "python3 bench/programs/wordcount/reference.py" \
  --candidate \
    "python3 bench/programs/wordcount/variants/v6_counts_unterminated_line.py" \
  --spec bench/programs/wordcount/spec.toml \
  --seeds bench/programs/wordcount/seeds \
  --budget 80 --seed 1
```

<!-- output: generated -->
```text
behaves-like 0.1.0
reference: python3 bench/programs/wordcount/reference.py
candidate: python3 bench/programs/wordcount/variants/v6_counts_unterminated_line.py

inputs: 80 (80 scored, 0 flaky)   behavior classes: 33
runs: 247 reference, 139 candidate
new classes per 100 inputs: 33
masks learned from reference runs: none (reference output was stable)
note: confirmation: 3 input(s) on which the candidate differed only in values or line
      order were run again on the reference (9 run(s)); for 0 of them the reference
      itself varies there

score
  classes agreeing: 30/33 = 0.909  (95% bootstrap interval 0.788-1.000)
  inputs agreeing:  77/80 = 0.963  (95% bootstrap interval 0.912-1.000)

divergences: 1 distinct
[1] stdout:content
    seen on 3 input(s) in 3 class(es): k003 k004 k005
    reproducer (5 units, from 90, one-minimal): args=["a"] file a="a"
    stdout [content] line 1: expected "0 1 1 a", got "1 1 1 a"
    expected: exit:0 stdout="0 1 1 a\n"
    actual:   exit:0 stdout="1 1 1 a\n"

result: DIVERGES
```

The reproducer is a file `a` that contains the single byte `a`: the reference reports 0
lines, the variant 1. The run also wrote a regression suite with the minimized inputs.
It replays without the generator and without the reference; an independently written
equivalent implementation passes it:

<!-- command: replay -->
```bash
behaves-like replay behaves-like-out/regression.suite.json \
  --candidate "python3 bench/programs/wordcount/equivalents/e1_whole_input_bytes.py"
```

<!-- output: replay -->
```text
behaves-like 0.1.0
reference: python3 bench/programs/wordcount/reference.py
candidate: python3 bench/programs/wordcount/equivalents/e1_whole_input_bytes.py

inputs: 1 (1 scored, 0 flaky)   behavior classes: 1
runs: 0 reference, 1 candidate
new classes per 100 inputs: 1
masks learned from reference runs: none (reference output was stable)
note: regression suite: 1 reproducer(s) found against python3
      bench/programs/wordcount/variants/v6_counts_unterminated_line.py

score
  classes agreeing: 1/1 = 1.000  (95% bootstrap interval 1.000-1.000)
  inputs agreeing:  1/1 = 1.000  (95% bootstrap interval 1.000-1.000)
  no disagreement seen; with 1 class that is compatible with up to 95.0% of classes
  disagreeing (95% bound)

result: AGREES on every behavior class exercised
```

The exit status is 0 when the candidate agrees on every behavior class, 1 when it
diverges, and 2 for usage errors, internal errors, a reference command that cannot be
started, and when nothing could be graded. `sh examples/demo.sh` runs a comparison and
two replays from a fresh clone without installing anything.

## Commands

| command | purpose |
|---|---|
| `behaves-like compare --reference CMD --candidate CMD [--spec FILE] [--seeds DIR] [--budget N \| --time SECONDS] [--format text\|json\|junit]` | generate inputs, compare, minimize, report |
| `behaves-like explore --reference CMD [--spec FILE] [--seeds DIR] [--budget N] -o SUITE` | build a suite from the reference alone |
| `behaves-like replay SUITE --candidate CMD [--reference CMD]` | grade a candidate against a saved suite |
| `behaves-like minimize CASE --reference CMD --candidate CMD` | shrink one failing input |
| `behaves-like bench [--budget N] [--runs N] [--smoke]` | run the evaluation on the fixture programs |

Useful options: `--seed N`, `--strategy novelty|random`, `--stderr exact|presence|ignore`,
`--no-mask`, `--timeout SECONDS`, `--max-output BYTES`, `--jobs N`.
`behaves-like COMMAND --help` lists all of them. For a reference whose output does not
vary, the same seed and budget give the same suite and the same report, byte for byte and
whatever the number of jobs; where the output varies, the values recorded as evidence for
a mask differ from run to run, because they are measured.

The JSON report and the suite file follow a versioned schema, documented in
[docs/SCHEMA.md](docs/SCHEMA.md). `--format junit` writes one test case per behavior class
for CI systems; the workflow in `.github/workflows/ci.yml` shows it in use.

The same operations from Python:

```python
from pathlib import Path
import behaves_like

report = behaves_like.compare(
    "python3 bench/programs/wordcount/reference.py",
    "python3 bench/programs/wordcount/variants/v6_counts_unterminated_line.py",
    spec=Path("bench/programs/wordcount/spec.toml"),
    seeds=Path("bench/programs/wordcount/seeds"),
    budget=80,
    seed=1,
)
print(report.agrees, report.score.classes.value)
for finding in report.findings:
    print(finding.signature, finding.case.describe())

suite = behaves_like.explore("python3 bench/programs/wordcount/reference.py", budget=50)
again = behaves_like.replay(suite, "python3 bench/programs/wordcount/reference.py")
```

## Writing a spec file

A spec file tells the generator what the command accepts, so that inputs exercise the
interface instead of being rejected as usage errors. It never says what the output should
be; that always comes from running the reference. It is optional: without one the
interface is taken from `--help` and the seeds. The spec of the line-sort fixture, shortened:

```toml
version = 1

[stdin]
format = "lines"              # none, text, lines, delimited, csv, json or kv

[[flag]]
names = ["-r", "--reverse"]   # a switch

[[flag]]
names = ["-k", "--key"]
value = "int"                 # int, float, string, char, choice or file
min = 1
max = 4

[[flag]]
names = ["-t", "--separator"]
value = "char"
chars = ",:;| "

[[flag]]
names = ["-o", "--output"]
value = "file"
role = "output"               # a name to write to; input files are created with content

[[positional]]
name = "FILE"
value = "file"
format = "lines"
min = 0
max = 3

[tokens]
words = ["apple", "Apple", "10", "9", "-3", "1.5", "x,y", ""]

[[example]]                   # a seed input, written inline
args = ["-k", "2", "-t", ","]
stdin = "b,2,x\na,10,y\nc,,z\n"
```

How to get to a useful spec:

1. Start without one. `behaves-like explore --reference CMD -o suite.json` prints a
   `grammar:` line per source that shows what was understood from the help text.
2. Look at the saturation line of the report and at the classes in the suite. If most
   inputs end in the same usage error, the generator does not know enough.
3. Add what the help text cannot say: value ranges (`min`, `max`), separator characters
   (`chars`), the format of input files (`format`), an option the command cannot work
   without (`required = true`), vocabulary (`[tokens] words`) and whole example lines for
   line syntaxes such as dates or expressions (`[tokens] lines`).
4. Add inputs you already know to matter as `[[example]]` entries or as files in a seed
   directory (`--seeds DIR`).

Keep declared ranges honest instead of wide: the generator probes just outside them on its
own, and invalid values are generated on purpose, because the way a command rejects bad
input is part of its behavior. The full format is in [docs/SPEC.md](docs/SPEC.md); the
eight spec files under `bench/programs/*/spec.toml` are working examples.

## Evaluation

The fixture programs under `bench/programs` are small text utilities written for this
repository: word count, line sort, column selection, JSON to CSV, CSV to JSON, date
formatting, a calculator and a template renderer. Each has a reference implementation,
variants with one planted divergence each (graded 1 to 3 by subtlety, across flag handling,
edge-case inputs, error messages and exit status, ordering, trailing newlines and large
inputs) and one or two equivalent implementations written separately from the reference,
which must not be flagged. Ground truth is in each fixture's `manifest.json`.

Everything below is the output of one command, committed as
[bench/results/results.md](bench/results/results.md) with the per-run records in
`bench/results/results.json`:

```bash
behaves-like bench --budget 400 --runs 3
```

The figure at the top of this page is drawn from the same file and is checked against it
by the tests:

```bash
python3 -m behaves_like.figure bench/results/results.json bench/results/detection.svg
```

<!-- results: begin -->
Produced by `behaves-like bench --budget 400 --runs 3` on 2026-12-30 (Linux-6.18.44-fc-v5796-x86_64-with-glibc2.39, 4 CPUs (Intel(R) Xeon(R) Processor @ 2.10GHz), 15.7 GiB RAM, Python 3.13.18, behaves-like 0.1.0).

Fixture programs: calc (14 divergent, 1 equivalent), colcut (8 divergent, 1 equivalent), csv2json (11 divergent, 1 equivalent), datefmt (12 divergent, 1 equivalent), json2csv (9 divergent, 1 equivalent), linesort (11 divergent, 2 equivalent), tmpl (13 divergent, 1 equivalent), wordcount (13 divergent, 2 equivalent).

Share of planted divergences detected within an input budget (mean over variants and 3 runs):

| strategy | 25 | 50 | 100 | 200 | 400 |
|---|---|---|---|---|---|
| novelty | 0.645 | 0.722 | 0.802 | 0.846 | 0.883 |
| random | 0.615 | 0.700 | 0.802 | 0.865 | 0.890 |

Detected at budget 400, by subtlety of the planted divergence:

| strategy | subtlety 1 | subtlety 2 | subtlety 3 |
|---|---|---|---|
| novelty | 1.000 (11 variants) | 0.939 (49 variants) | 0.753 (31 variants) |
| random | 1.000 (11 variants) | 0.952 (49 variants) | 0.753 (31 variants) |

Behavior classes exercised (mean over programs and runs):

| strategy | 25 | 50 | 100 | 200 | 400 |
|---|---|---|---|---|---|
| novelty | 17.542 | 29.667 | 50.042 | 81.583 | 130.083 |
| random | 17.792 | 29.625 | 48.208 | 77.792 | 123.000 |

Detected at budget 400, by category of the planted divergence:

| category | variants | novelty | random |
|---|---|---|---|
| edge-case | 25 | 0.853 | 0.840 |
| error-handling | 16 | 0.917 | 0.896 |
| flag-handling | 21 | 0.905 | 0.905 |
| large-input | 10 | 0.733 | 0.867 |
| ordering | 9 | 0.889 | 0.889 |
| trailing-newline | 10 | 1.000 | 1.000 |

Detection at budget 400 in each run (all programs): novelty 0.890, 0.868, 0.890; random 0.890, 0.890, 0.890.

Of 91 planted divergences, 77 were detected in every run of both strategies; 3 were detected in more runs by novelty than by random and 4 in more runs by random. Detected in no run of either strategy: datefmt/v2-century-leap-day-accepted, json2csv/v7-big-integers-through-float, tmpl/v12-filters-right-to-left, tmpl/v2-vars-file-beats-define, tmpl/v3-first-define-wins, tmpl/v9-trim-strips-all-whitespace, wordcount/v9-cluster-error-names-argument.

New behavior classes per hundred inputs (saturation; mean over programs and runs):

| strategy | 1-100 | 101-200 | 201-300 | 301-400 |
|---|---|---|---|---|
| novelty | 50.042 | 31.542 | 25.542 | 22.958 |
| random | 48.208 | 29.583 | 23.833 | 21.375 |

Per program at budget 400 (mean over 3 runs): planted divergences detected and behavior classes exercised.

| program | variants | detected, novelty | detected, random | classes, novelty | classes, random |
|---|---|---|---|---|---|
| calc | 14 | 14.000 | 14.000 | 124.000 | 125.333 |
| colcut | 8 | 8.000 | 8.000 | 123.333 | 120.333 |
| csv2json | 11 | 11.000 | 11.000 | 62.000 | 50.667 |
| datefmt | 12 | 11.000 | 10.333 | 260.333 | 239.333 |
| json2csv | 9 | 8.000 | 8.000 | 133.667 | 136.667 |
| linesort | 11 | 10.333 | 10.333 | 171.667 | 156.000 |
| tmpl | 13 | 6.667 | 7.333 | 91.333 | 90.333 |
| wordcount | 13 | 11.333 | 12.000 | 74.333 | 65.333 |

False alarms on equivalent implementations (60 gradings, 24000 inputs):

| comparison | gradings flagged | inputs flagged |
|---|---|---|
| learned masks and confirmation runs (`compare`) | 0 | 0 |
| learned masks only (`replay` without `--reference`) | 0 | 0 |
| raw output, no masks (`--no-mask`) | 36 | 2494 |

Mean width of the 95 % bootstrap interval for divergent candidates (novelty strategy; candidates with a perfect score at that budget are left out, their interval has width 0):

| interval | 25 | 50 | 100 | 200 | 400 |
|---|---|---|---|---|---|
| class score | 0.273 | 0.207 | 0.157 | 0.128 | 0.105 |
| case agreement | 0.211 | 0.142 | 0.097 | 0.068 | 0.047 |

Minimized reproducers (novelty, seed 0, budget 400): 140 findings for 81 variants after deduplication; median size 13.000 units, from a median of 48.000 before shrinking; largest 8582; 131 of 140 one-minimal; median 68.500 predicate tests each.

Run time: 290625 program runs for exploration and grading (exploration 1154.5 s, grading 2446.5 s; 80.700 runs per second), 28050 more for minimization (758.9 s). The seconds are summed over tasks that ran 3 at a time; the whole benchmark took 3507.0 s of wall-clock time.
<!-- results: end -->

<!-- reading: begin -->
What the tables say, and what they do not:

- **Novelty guidance does not detect more planted divergences than the random baseline.**
  With 400 inputs per program it detects 0.883 of them and the baseline 0.890. It is ahead
  at 25 and 50 inputs (0.645 against 0.615 at 25), equal at 100 and behind at 200 and 400.
  The per-run line shows how small these differences are: two of the three novelty runs
  reach the 0.890 of every baseline run and one reaches 0.868. Per variant, 3 are found in
  more runs with novelty guidance and 4 in more runs by the baseline. What the feedback
  does buy is breadth: 130.083 behavior classes per program against 123.000 at 400 inputs.
  On these fixtures the additional classes did not contain additional planted divergences;
  the generator and the grammar, which both strategies share, do most of the work.
- **Seven planted divergences are found by no run of either strategy.** Each needs a
  combination or a value that independent draws from a grammar produce only by chance: the
  same `-D` name defined twice, or defined both in a `--vars` file and with `-D` (tmpl v3,
  v2); two filters that do not commute, applied to a value with blanks around it (tmpl
  v12); a carriage return at the end of a value (tmpl v9); a leap day in a century year
  that is not a leap year (datefmt v2); an integer too large to survive a conversion to
  floating point (json2csv v7); an unknown option letter inside a cluster of valid ones
  (wordcount v9). An example input in the spec reaches such a case; the generator alone
  did not within this budget.
- **Subtlety and category.** Every variant of subtlety 1 is detected; of subtlety 3 it is
  0.753 with either strategy. Trailing-newline divergences are always found (1.000). With
  novelty guidance, large-input divergences are found least often (0.733); the baseline
  finds 0.867 of them, the largest difference between the strategies in that table and one
  that goes against the feedback.
- **The budget does not exhaust the programs.** The last hundred inputs still reach 22.958
  new classes per program with novelty guidance and 21.375 with the baseline. A score from
  400 inputs is a statement about the classes reached so far, which is why every report
  prints the saturation next to the score.
- **False alarms.** None of the 60 gradings of equivalent implementations is flagged when
  the learned masks are applied, with or without confirmation runs. On raw output 36 are
  flagged, on 2494 of 24000 inputs. Those 36 are all the gradings of the five fixtures
  whose reference has an option with run-dependent output (an address-like token, a
  temporary path, a timestamp, an elapsed time, an unordered listing); the equivalents of
  the other three fixtures agree byte for byte.
- **Reproducers.** 140 findings for 81 variants: many variants are reported more than
  once, because one defect shows as several kinds of difference (in standard output alone,
  in standard output and a trace on standard error, as a changed exit status) and each
  kind is a finding of its own. The median reproducer has 13.000 units, from a median of
  48.000 before shrinking. 131 of 140 are one-minimal; the others reached the limit of
  predicate tests first and are marked as not minimal in the report. The largest has 8582
  units and is one-minimal: its divergence sits at an internal block boundary and needs an
  input long enough to reach it.
- **Intervals.** For a divergent candidate the 95 % interval of the class score is 0.273
  wide at 25 inputs and 0.105 at 400; for the share of agreeing inputs it is 0.211 and
  0.047. The class score has fewer units behind it, so its interval is wider. That is the
  price of a score that near-duplicate inputs cannot move.
- **Run time.** 80.700 program runs per second of task time, with three tasks at a time;
  nearly all of it is start-up time of the programs under test, which here are Python
  scripts. Shrinking the 140 reproducers took 28050 further runs.

The fixtures and their planted divergences were written for this evaluation, by the author
of the tool. The rates describe how the tool does on these programs and say little about
arbitrary ones; "Threats to validity" in [docs/METHOD.md](docs/METHOD.md) lists what else
limits these numbers.
<!-- reading: end -->

`behaves-like bench --smoke` runs a reduced version (one run, 60 inputs per program) in a
few minutes; CI runs it on every push.

### Installed programs

`sh examples/installed_printf.sh` compares three independently written implementations of
the POSIX `printf` utility that were installed on the development machine: the GNU
coreutils program as the reference, and the `printf` built into dash and into bash as
candidates, with `examples/installed/printf.spec.toml` as the spec and stderr compared by
presence only (each implementation prefixes messages with its own name). Versions, from
`bench/results/installed/versions.txt`:

<!-- installed: versions -->
```text
reference: printf (GNU coreutils) 9.4
candidate: dash 0.5.12-6ubuntu5 (builtin printf)
candidate: GNU bash, version 5.2.21(1)-release (x86_64-pc-linux-gnu) (builtin printf)
system: Linux x86_64
```

| candidate | distinct divergences | classes agreeing | inputs agreeing |
|---|---|---|---|
| dash builtin | 5 | 82/143 = 0.573 | 187/300 = 0.623 |
| bash builtin | 7 | 88/143 = 0.615 | 195/300 = 0.650 |

The low scores come from a handful of systematic differences. The minimized reproducers,
as listed in `bench/results/installed/printf-dash.report.txt` and
`printf-bash.report.txt`:

| difference | reproducer | coreutils | builtin |
|---|---|---|---|
| arguments are left over and the format has no conversion | `args=["", ""]` | warns on stderr | silent (dash, bash) |
| the format starts with `-` | `args=["-0"]` | prints it | rejects it as an option, exit status 2 (dash, bash) |
| no operands | `args=[]` | exit status 1 | exit status 2 (dash, bash) |
| integer out of range | `args=["%d", "9900000000000000000"]` | exit status 1 | exit status 0 (bash) |
| hexadecimal floating point | `args=["%a", "9"]` | prints `0x9p+0` | prints `0x1.2p+3` (dash) |
| field width out of range | `args=["%*a", "", "a", "9900000000000000000"]` | stops with an error | prints the conversion anyway (bash) |

The first row alone accounts for 88 of the 300 inputs: the generator often passes more
arguments than the format consumes. Whether a difference is a defect is not for the tool
to say; it depends on which behavior a caller relies on. The regression suites with these
inputs are committed next to the reports and replay with `behaves-like replay`.

## Design decisions and trade-offs

The reasoning behind each of these, and the alternatives that were tried, are in
[docs/DESIGN.md](docs/DESIGN.md); [docs/METHOD.md](docs/METHOD.md) states the method and
the evaluation protocol.

- **Behavior classes come from the reference alone.** A class is the set of inputs with
  the same fingerprint of reference behavior: status, wording of the first stderr line
  with values replaced by their kind, a coarse shape of stdout, kinds of file changes. The
  fingerprint is coarse on purpose. A finer one puts every input in its own class and the
  class score becomes the input score; a coarser one leaves two or three classes. The cost:
  two defects that fall into one class cost the candidate one class, not two.
- **Exploration never looks at the candidate.** A suite depends on the reference, the
  grammar, the seed and the budget only, so it can be reused, and scores of different
  candidates on one suite are comparable. The cost: no search directed at a particular
  candidate's weak spots.
- **Masks need evidence.** Every input costs at least two reference runs, which doubles
  exploration time. In return, a mask exists only where the reference was seen to vary, it
  has a type, it is no wider than the values that were seen, and it is listed in every
  report. A candidate that prints a different number in a position where the reference's
  number does not vary is reported.
- **Agreement by chance is handled by running again, not by guessing.** Two runs can agree
  by accident (two lines in the same order, the same timing value). Inputs for which that
  is plausible are run more often during exploration, and during grading the reference is
  run again on inputs where the candidate differs only in values or line order.
- **stderr is compared exactly by default.** Error messages are part of a command-line
  interface. `--stderr presence` and `--stderr ignore` exist for comparing independent
  implementations, as in the `printf` comparison above.
- **Minimization keeps the signature.** A shrinking step is accepted only if the candidate
  still differs in the same way, so the reproducer shows the defect that was found and not
  another one met on the way. Leftover names and characters are normalized so that the
  same defect is not listed several times.
- **The class score is the headline, the input score is printed next to it.** The input
  score rises when the generator produces many easy inputs; the class score does not. Both
  get a percentile bootstrap interval, computed exactly from the binomial distribution, so
  reports are deterministic. A perfect score gets the bound a sample of that size
  supports, instead of an interval of width zero.
- **Novelty guidance is adaptive, and buys less than hoped.** The first version mutated
  corpus entries most of the time and lost to the random baseline on these fixtures. The
  current version measures which source of inputs finds new classes and follows that. In
  the tables above it reaches more behavior classes than the baseline and detects no more
  of the planted divergences. It stays the default because the score is computed over
  classes; `--strategy random` selects the baseline.
- **Standard library only, no sandbox.** The tool has no runtime dependencies and makes no
  attempt to confine the programs it runs.

## Limitations

- It is a test, not a proof. A perfect score means that no difference was found on the
  classes that were exercised. The report says how many that was and whether new ones were
  still appearing.
- The class score depends on the fingerprint definition. Scores are comparable only for
  the same suite and the same version of the tool.
- Candidates run with the permissions of the user. Writes to `HOME` and `TMPDIR` are
  redirected and listed; a write to another absolute path is neither prevented nor
  detected. Run untrusted candidates inside a container or a virtual machine.
- A program's own name is compared like any other output. A candidate under another file
  name differs from the reference wherever both print their name, as programs that use
  `argparse` do in the usage line of `--help` and of error messages, although it behaves
  the same. A candidate with the reference's file name in another directory is not
  affected. `--stderr presence` hides the difference in error messages only, together with
  real differences in them.
- Only variation that shows within a session is measured. Output that depends on the date
  or the hour does not vary between two runs a second apart; a suite replayed later then
  reports that line as a divergence. A duration printed with few digits can come out equal
  in every reference run of an input; then no mask is learned, and an equivalent
  implementation that takes a little longer is reported as diverging on that input. This
  happened in one CI run, on an input of the line-sort fixture that asks for its timing
  line, in a small suite built from the fixture's example inputs only; the benchmark
  suites, with 400 inputs each, did not show it (false-alarm table). The mask types are
  timestamp, path, number, address-like token and line order; any other variation makes
  the input flaky and unscored.
- The candidate is run once per input. A candidate whose own output varies is reported as
  diverging on the runs where it differs, and such divergences may not reproduce.
- Programs get standard input from a file and no terminal. Interactive programs, programs
  that talk to a network, and long-running services are out of scope. Environment
  variables are fixed, not varied.
- Output is compared up to the output limit (1 MiB per stream by default); a difference
  beyond it is not seen.
- Generation is as good as the grammar. Without help text, spec or seeds the inputs are
  generic, and a program with a line syntax of its own (dates, expressions) needs example
  lines in the spec before its normal paths are reached.
- Options and values are drawn independently of each other. A divergence that shows only
  for a particular combination (the same option given twice with different values, a name
  defined both in a file and on the command line, a value at a numeric boundary) is found
  by chance or not at all. The planted divergences that no run of the evaluation detected
  are of this kind; an example input in the spec is the way to reach such a case today.
- Throughput is bounded by process start-up: the run-time line of the evaluation gives the
  number of program runs per second on the machine used.
- POSIX only (process groups, signals). Developed and tested on Linux.
- The evaluation fixtures were written by the author of the tool. Detection rates on them
  do not carry over to arbitrary programs; see "Threats to validity" in
  [docs/METHOD.md](docs/METHOD.md).

## Roadmap

Not done in this version:

- The program's own name as measured variation: learn both names from the two commands
  and mask the name where each program prints its own in the same place, with a note in
  the report and an option to turn it off.
- Isolation of candidate runs (namespaces or containers) instead of relying on the caller.
- Control of the clock seen by the programs, to measure output that changes with the date.
- Varying environment variables and locale as part of the input.
- Deliberate combinations in generation: an option repeated with another value, one name
  in a file and on the command line, values at numeric boundaries.
- A larger evaluation: more repetitions per strategy and programs not written for the tool.
- Shrinking of structured content (JSON trees, CSV columns) as units of their own.

## Documentation

- [docs/DESIGN.md](docs/DESIGN.md): decisions, alternatives and their costs
- [docs/METHOD.md](docs/METHOD.md): definitions, procedure, statistics, evaluation protocol
- [docs/SPEC.md](docs/SPEC.md): the spec file format
- [docs/SCHEMA.md](docs/SCHEMA.md): the JSON report and suite formats
- [docs/PAPER.md](docs/PAPER.md): a short technical report: problem, method, evaluation,
  limitations, related work
- [examples/README.md](examples/README.md): the offline demo and the comparison of
  installed programs
- [CONTRIBUTING.md](CONTRIBUTING.md): development setup and checks
- [CHANGELOG.md](CHANGELOG.md)

## Development

```bash
python3 -m pip install -e ".[dev]"
ruff check . && ruff format --check .
mypy --strict src
pytest
behaves-like bench --smoke --out bench-smoke
```

The tests run the same examples on every machine. `pytest -m hypothesis
--hypothesis-profile=randomized` tries the property tests on new examples and prints the
seed that repeats the run; see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT, see [LICENSE](LICENSE).
