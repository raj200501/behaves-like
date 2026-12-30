# behaves-like: conformance testing of command-line programs against a reference

*A short technical report on the tool in this repository. The numbers are those of
[bench/results/results.md](../bench/results/results.md); the method is described in full
in [METHOD.md](METHOD.md) and the decisions behind it in [DESIGN.md](DESIGN.md).*

## Abstract

A program written to replace another one is usually checked on a few example inputs.
behaves-like takes the reference program itself as the specification. It generates test
inputs, groups them by the kind of behavior the reference shows, masks only the
run-to-run variation it has measured on the reference, compares a candidate on every
input, shrinks each difference to a small reproducer, and reports the share of behavior
classes on which the candidate agrees. On eight small text utilities with 91 planted
divergences, 400 generated inputs detect 0.883 of the divergences, and 0.890 with a
random baseline that uses no feedback. No equivalent implementation is flagged under the
learned masks, where a comparison of raw output flags 36 of 60 gradings. Seven planted
divergences are found by neither strategy.

## 1 Problem

"Passes the examples" is a weak statement about a replacement: a port, a rewrite, a
faster implementation or the work of a coding agent. A few examples exercise a few
behaviors, and nothing says how much of the reference's behavior they covered. A check
that is stronger needs three things. It needs inputs that reach behaviors the examples
do not. It must not report differences that the reference itself shows from one run to
the next, such as a duration or a temporary path. And it has to say how much was
exercised, so that a perfect score on little evidence is not read as proof.

Both programs are treated as opaque: the tool runs commands and reads what they print
and write.

## 2 Method

**Observation.** A test input is a list of arguments, standard input and files. A run
happens in a fresh scratch directory and yields an observation: exit status, standard
output, standard error and the changes to files.

**Test-input generation.** An input grammar is built from the reference's help text, an
optional spec file and seed inputs. Inputs are drawn from the grammar or made by mutating
earlier inputs with operations that know the structure of the content (lines, delimited
fields, CSV, JSON). The novelty strategy keeps an input as a parent for mutation when the
reference shows a behavior on it that was not seen before; the random baseline draws
without that feedback.

**Behavior classes.** Each input is labelled with a fingerprint of the reference's
observation: the status, the form of the first error line, the shape of the output and
the kinds of file changes. Inputs with the same fingerprint form a class.

**Measured masking.** The reference runs at least twice on every input, in scratch
directories with different names. Where two runs differ, a typed mask (timestamp, path,
number, address-like token, unordered lines) is learned together with the evidence for
it, and a mask is no wider than the values that were seen to vary. Variation that no mask
type explains marks the input as flaky, and such an input is not scored. Nothing is
masked without a measurement.

**Comparison and minimization.** The candidate runs once per input and is compared under
the masks. Differences are typed, and the set of difference kinds is the signature of a
divergence. Up to two failing inputs per signature are shrunk by delta debugging, the
simplification of failure-inducing input [1], toward a reproducer from which no single
unit can be removed, and findings are deduplicated by reproducer and signature.

**Score.** The headline is the share of behavior classes on which the candidate agrees on
every input, with a bootstrap interval [3], next to the share of inputs. When nothing
disagrees, the report gives the largest share of disagreeing classes that the number of
classes exercised is still compatible with.

## 3 Evaluation

The fixtures under `bench/programs` are eight text utilities written for this
repository. Each has a reference, variants with one planted divergence each, and
equivalent implementations that must not be flagged; planting one difference per variant
follows the idea of mutation analysis. All numbers come from one command,

```bash
behaves-like bench --budget 400 --runs 3
```

run on 2026-12-30; the machine is recorded at the top of the results file.

Share of the 91 planted divergences detected within an input budget:

| strategy | 25 | 50 | 100 | 200 | 400 |
|---|---|---|---|---|---|
| novelty | 0.645 | 0.722 | 0.802 | 0.846 | 0.883 |
| random | 0.615 | 0.700 | 0.802 | 0.865 | 0.890 |

- **Feedback does not pay off in detection.** The novelty strategy exercises more
  behavior classes per program at 400 inputs (130.083 against 123.000 on average) but
  detects no more planted divergences than the random baseline.
- **Subtle divergences are missed more often.** At 400 inputs the novelty strategy
  detects 1.000, 0.939 and 0.753 of the divergences of subtlety 1, 2 and 3. Of the 91
  divergences, 77 are detected in every run of both strategies and 7 in no run; each of
  the seven needs a combination or a value that independent draws from the grammar
  produce only by chance.
- **Masking removes the false alarms.** Over 60 gradings of equivalent implementations
  with 24000 inputs, no grading is flagged under the learned masks, with or without
  confirmation runs. On raw output 36 gradings and 2494 inputs are flagged.
- **Intervals narrow with the budget.** For divergent candidates the mean width of the
  interval of the class score falls from 0.273 at 25 inputs to 0.105 at 400.
- **Reproducers are small.** 140 findings for 81 variants have a median size of 13.000
  units, from a median of 48.000 before shrinking; 131 of 140 are one-minimal.

Outside the fixtures, the `printf` built into two shells was compared with the GNU
coreutils program; the reports are in
[bench/results/installed](../bench/results/installed) and are summarized in the README.

## 4 Limitations

- It is a test, not a proof: a perfect score says that no difference was found on the
  classes exercised.
- The class score depends on the definition of the fingerprint, so scores are comparable
  only for the same suite and the same version of the tool.
- Only variation that shows within a session is measured. Output that depends on the
  date is not seen to vary, and a value that comes out equal in every reference run is
  compared exactly.
- A program's own name is compared like any other output, so a candidate under another
  file name differs wherever both programs print their name.
- Options and values are drawn independently; a defect that needs a particular
  combination is found only by chance or through an example in the spec file.
- The evaluation uses eight small programs written for the tool, three runs per
  strategy, and one machine.

## 5 Related work

Using one program as the oracle for another is known as differential testing, drawing
inputs at random to check a stated property is the approach of property-based testing
tools, and measuring a test by the planted defects it detects is known as mutation
analysis. This report names these three ideas without a reference, because no source for
them could be checked while it was written. Shrinking a failing input while the failure
persists is the simplification of failure-inducing input [1], commonly called delta
debugging. Rewarding an input for showing behavior that was not seen before, and not for
progress toward an objective, is the idea of novelty search [2]; here it is applied to
fingerprints of the reference's behavior, and on these fixtures it does not detect more
than random generation. The intervals are bootstrap intervals [3].

## References

What was opened and checked for this report, on 2026-12-30, is the registration record
of each DOI (Crossref): the bibliographic details of all three, and the abstracts of [2]
and [3]. The full texts were not opened, so each is cited only for the idea that its
title or abstract names.

1. A. Zeller and R. Hildebrandt. Simplifying and isolating failure-inducing input. *IEEE
   Transactions on Software Engineering* 28(2), 183-200, 2002. doi:10.1109/32.988498
2. J. Lehman and K. O. Stanley. Abandoning objectives: evolution through the search for
   novelty alone. *Evolutionary Computation* 19(2), 189-223, 2011.
   doi:10.1162/EVCO_a_00025
3. B. Efron. Bootstrap methods: another look at the jackknife. *The Annals of Statistics*
   7(1), 1-26, 1979. doi:10.1214/aos/1176344552
