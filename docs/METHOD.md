# Method

This file states the method precisely enough to reimplement it or to argue with it:
the definitions, the procedure, the statistics, the evaluation protocol and the threats to
the validity of the reported numbers. The reasons for each choice are in
[DESIGN.md](DESIGN.md); the file formats are in [SPEC.md](SPEC.md) and
[SCHEMA.md](SCHEMA.md).

## 1. Definitions

**Program.** A command line (`python3 tool.py`, `/usr/bin/printf`) that can be started
any number of times. Nothing else is assumed: the tool starts it and reads what it prints
and writes.

**Input.** A triple of arguments, standard input bytes and a set of input files (relative
name and content) placed in the working directory before the run.

**Observation.** What one run of a program on one input shows from outside:

- the status: `exit:N`, `signal:NAME`, `timeout` or `output-limit`;
- standard output and standard error, as bytes, cut at the output limit;
- the changes in the working directory: every file created, modified or deleted, with
  content and permission bits.

Timestamps and ownership of files, run time and memory use are not part of the
observation.

**Reference and candidate.** The reference is the program whose behavior is taken as
correct by definition. The candidate is the program under test.

**Fingerprint.** A string computed from the input and the reference's observation on it:

```
status | err: <first stderr line, values replaced by kind>
       | out: <shape of stdout> | files: <kinds of changes>
```

The stdout shape consists of a bucketed line count and its relation to the number of input
records, whether the output ends in a newline, the number of fields of the smallest line in
sort order and whether all lines have the same number of fields, the character classes that
occur, and the character class of that line's first character. No feature depends on a
value that can differ between two runs on the same input, or on line order.

**Behavior class.** The set of inputs with the same fingerprint. Classes are defined by
the reference alone and exist before any candidate is run.

**Mask.** A typed statement about where the reference's output varies between runs on the
same input, with the differing values as evidence. Kinds: `timestamp`, `path`, `number`,
`address` (each a line template with typed holes) and `unordered` (the lines of a stream
are compared as a multiset). A mask is created only from reference runs that differed.

**Divergence.** The candidate's observation on an input differs from the reference's after
the masks that apply to that input have been applied to both. Every difference has an
aspect (`status`, `stdout`, `stderr`, `files`) and a kind (for text: `missing`,
`unexpected`, `final-newline`, `line-order`, `whitespace`, `case`, `line-count`,
`content`). The sorted set of `aspect:kind` pairs is the divergence's *signature*.

**Reproducer.** An input on which the candidate diverges with a given signature and from
which no single unit (argument, file, line, character) can be removed without losing that
divergence: it is *one-minimal*.

## 2. Procedure

```
explore(reference, grammar, seed, budget) -> suite
grade(suite, candidate[, reference])      -> report
compare = explore, then grade with the reference at hand
```

### 2.1 Exploration

1. Build a grammar from the spec file, the reference's `--help` output and the seed
   inputs.
2. Run the seed inputs, then generated inputs until the budget is used. Under the
   `novelty` strategy the next input is either a fresh draw from the grammar or a mutant
   of an earlier input that reached a new class; the split between the two follows the
   share of new classes each source produced among its last 40 inputs. Under the `random`
   strategy every input is an independent draw, half from the grammar and half a mutant of
   a seed.
3. Run every input on the reference at least twice, in scratch directories with names of
   different length. If the first output contains a date or time, the second run waits
   until the clock has moved on by more than a second.
4. If the runs differ, run a third time and derive masks. A difference that no typed mask
   explains marks the input as *flaky*; it is kept in the suite, reported, and never
   scored.
5. Assign the input to its class. Masks whose template contains a literal word are shared
   within the class.
6. At the end, inputs whose runs agreed but whose output has a line of a form that varies
   in another class, or few lines where line order varies in another class, are run again,
   and so is every unflagged input of a class that contains a flaky input (see DESIGN.md,
   "Chance agreement").

The suite stores the inputs, the reference's observation on each, the classes, the masks
with their evidence, and the grammar. It does not depend on any candidate.

### 2.2 Grading

1. Run the candidate once on every input of the suite.
2. Compare each observation with the stored one under the masks of the input and its
   class.
3. With the reference at hand: an input whose divergence consists only of typed values or
   line order is run on the reference again. If the reference varies there, the new mask
   is recorded and the comparison repeated.
4. Group the diverging inputs by signature. Shrink up to two inputs per signature, the
   smallest first, by delta debugging over arguments, files, lines and characters. The
   predicate runs the reference and the candidate on the trial input, requires the same
   signature, and when it holds runs the reference once more to rule out that the
   difference is the reference's own variation. At the fixpoint, file names and the
   letters and digits of content and operands are replaced by fixed ones where the
   divergence stays (in content of at most 32 characters, every other character that is
   not white space as well), and the removal passes are repeated.
5. Deduplicate findings by reproducer and signature.

Without the reference (`replay SUITE --candidate CMD`), steps 3 and 4 are skipped and the
failing inputs are reported unshrunk.

## 3. Score

Let the suite have classes `K_1 .. K_m` over its scored inputs, and let `a(x)` be 1 when
the candidate agrees with the reference on input `x`.

- **Class score** = (number of classes `K_i` with `a(x) = 1` for every `x` in `K_i`) / `m`.
- **Input agreement** = (number of scored inputs with `a(x) = 1`) / (number of scored
  inputs).

The class score is the headline. Adding an input that falls into an existing class and on
which the candidate behaves as on the other inputs of that class does not change it; the
input agreement rate does change. This property is tested
(`tests/test_score.py`).

**Interval.** Each proportion `k/n` is reported with a percentile bootstrap interval at
95 %. Resampling `n` units with replacement gives a count distributed as
Binomial(`n`, `k/n`), so the 2.5 % and 97.5 % percentiles are taken from that distribution
directly. The interval is deterministic. It treats classes (or inputs) as an independent
sample of the classes (or inputs) the generator can reach, which they are not exactly:
novelty guidance favors inputs unlike the earlier ones. Read it as the resampling spread of
the score on this suite, not as a confidence statement about all possible inputs.

**Perfect scores.** A percentile bootstrap interval of `n/n` has width zero. The report
then adds `1 - 0.05^(1/n)`, the largest disagreement rate under which `n` agreements out of
`n` independent units still have probability 5 %.

**No scored input.** If the suite has no input, or every input is flaky, there is no
score; the result is `NOT GRADED` (exit status 2). A reference command that cannot be
started is an error (exit status 2) and never becomes an expected behavior.

**Grader strength.** The number of classes exercised and the number of new classes in each
successive window of 100 inputs are reported with every score. A window that still finds
many new classes says that a larger budget would test more.

## 4. Evaluation protocol

The evaluation (`behaves-like bench`) uses the fixture programs under `bench/programs`.
Each fixture has a reference, variants with exactly one planted divergence each, and
equivalent implementations written separately from the reference. Ground truth is known by
construction and stored in `manifest.json`; every variant carries a witness input on which
it differs from the reference, and `tests/test_fixtures.py` checks the witnesses and runs
the equivalents on all seeds and witnesses.

For each fixture, each strategy and each of `--runs` seeds, one suite is explored at the
largest budget, and every variant and equivalent is graded against it the way `compare`
grades, without minimization.

- **Detection at budget b**: the candidate diverges on at least one of the first `b`
  inputs. The generator is sequential and does not know the budget, so the first `b`
  inputs of a larger run are the inputs of a run with budget `b`. The masks are those of
  the whole run. A shorter run has seen less variation and can only have fewer masks, so
  it would flag at least the inputs counted here. Detection at the largest budget is also
  broken down by the subtlety and by the category of the planted divergence, and listed
  per run, so that the spread between runs is visible next to the difference between the
  strategies.
- **False alarm**: an equivalent implementation diverges on at least one input. Counted
  under three comparisons: learned masks plus confirmation runs (`compare`), learned masks
  only (`replay` without the reference), and raw output (`--no-mask`).
- **Reproducer size**: for one suite per fixture (novelty, seed 0), every variant is graded
  with minimization, one reproducer per signature. Size is the number of arguments and
  files plus the number of bytes in all arguments, file names, standard input and file
  content.
- **Interval width**: the width of the 95 % interval of both scores at each budget,
  averaged over the divergent variants that the first `b` inputs detect.
- **Run time**: number of program runs and seconds, split into exploration, grading and
  minimization. Program runs are counted where they happen. The seconds of each stage are
  summed over tasks that ran concurrently; the wall-clock time of the whole benchmark is
  given next to them.

The tables in the README are the content of `bench/results/results.md`, written by that
command; `bench/results/results.json` holds the record of every run.

## 5. Threats to validity

- **The fixtures were written for this tool.** The planted divergences cover the
  categories the project set out to detect (flag handling, edge-case inputs, error messages
  and exit status, ordering, trailing newlines, large inputs), and the spec files were
  written with the generator in mind. Detection rates on these fixtures do not predict
  detection rates on arbitrary programs. The comparison of installed `printf`
  implementations (`examples/installed_printf.sh`) is the one data point from programs
  that were not written for the tool, and it has no ground truth beyond reading the
  reproducers.
- **One author.** The equivalent implementations were written separately from the
  references but by the same person, so they share that person's reading of the interface.
  Two teams would disagree more.
- **Few repetitions.** Three seeds per strategy is enough to see large effects and not
  enough to rank the strategies when they are close. The per-variant comparison in the
  results says how many variants each strategy detects more often; no significance test
  is reported.
- **Class definition.** The class score depends on the fingerprint. A coarser or finer
  fingerprint gives other scores for the same candidate; only scores computed with the
  same version of the tool on the same suite are comparable.
- **Nondeterminism that was not measured.** A value that changes with the hour or the
  date, or once in thousands of runs, is not seen to vary during exploration and is
  compared exactly.
- **Time measurements** were taken on one machine with other processes present, with
  several explorations running at once. They show the order of magnitude.
