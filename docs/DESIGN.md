# Design notes

This file records the engineering decisions behind behaves-like, including the ones taken
where the requirements left a choice open. Each entry says what was decided, why, and what
it costs. Measured consequences are in the README's evaluation section; this file gives the
reasoning.

## Scope

behaves-like runs two command-line programs on the same inputs and compares what an
outside observer can see: exit status, standard output, standard error, and the files the
program creates, changes or deletes in its working directory. It never reads, links
against or instruments either program. Everything it knows about a program it learned by
running it.

## Observation model

**One run = one fresh directory tree.** Each run gets its own root (`bl-<label>-<random>`)
with three subdirectories: `work` (the working directory, where input files are placed),
`home` and `tmp`. The environment is rebuilt for every run: `PATH` is inherited, `HOME` and
`TMPDIR` point into the run root, `LANG` and `LC_ALL` are `C.UTF-8`, `TZ` is `UTC`, and
nothing else is passed through except variables set in the spec or the run configuration.
This removes the most common sources of accidental difference between two runs (locale,
time zone, leftover files) before any masking is needed.

**Standard input is a regular file, never a terminal or an open pipe.** A program that
reads standard input gets end-of-file after the supplied bytes. A program that insists on a
terminal (`/dev/tty`) fails to open it, because the run is its own session without a
controlling terminal; that failure is then simply part of the observed behavior.

**Limits end a run; they are not errors of the tool.** A run that exceeds the time limit is
recorded with status `timeout`, one that prints more than the output limit with status
`output-limit` and the output cut at the limit. Both statuses are compared like any exit
status, so a candidate that hangs where the reference terminates is a divergence.

**The whole process group is killed after every run**, also after a normal exit, so that
background children a program leaves behind cannot outlive the run, write into a later
run's observation, or accumulate.

**Writes outside the working directory are not prevented.** There is no sandbox: a program
run by behaves-like has the permissions of the user. Redirecting `HOME` and `TMPDIR` catches
the well-behaved cases (files left there are listed as `escapes` in the observation, for
information; they are not compared). A program that writes to an absolute path elsewhere
is not detected. Running untrusted candidates needs an isolation layer around behaves-like
(a container or a virtual machine); building one into the tool was judged out of scope for
a standard-library-only package.

**Files are compared with content and permission bits, not timestamps or ownership.** File
content is kept up to a size limit; above it the content is cut and marked.

## Behavior classes

The reference is opaque, so the tool needs its own notion of "a kind of behavior". A
behavior class is the set of inputs whose reference observation has the same *fingerprint*:
the status, the first line of stderr with numbers and quoted strings abstracted, a coarse
shape of stdout (how many lines relative to the input, whether it ends in a newline, field
structure, character classes) and the kinds of file changes. The fingerprint is built only
from the reference's observable behavior, so classes exist before any candidate is looked
at.

The abstraction is deliberately coarse. A fingerprint that included the output text would
put every input in its own class, and the class score would collapse into the per-input
agreement rate. One that only looked at the exit status would have two or three classes for
most utilities. The chosen level separates, for a typical text utility, a few dozen to a
couple of hundred classes: normal output of different shapes, each distinct error message,
empty output, file output.

Consequence: two inputs that take different paths through the program but produce output of
the same shape share a class. The class score therefore under-counts distinct defects that
sit in one class and is best read as "share of observable behavior kinds that are right",
not as path coverage.

## Test-input generation

**Grammar from three sources.** A spec file (`docs/SPEC.md`), the reference's own `--help`
output and seed inputs are merged, the spec taking precedence. Help text is parsed for
argparse-style and GNU-style option lists; the parser never fails, it just finds less.

**Structure-aware content.** Generated standard input and input files follow a declared or
inferred format (lines, delimited fields, CSV, JSON, key=value), and mutation works on the
structure: lines, fields, columns, JSON tree nodes. Every format includes the cases that
break text utilities in practice: empty input, no final newline, blank lines, CRLF,
non-ASCII and invalid UTF-8, very long lines, and a few inputs large enough to cross
internal buffer sizes (content is capped at 256 KiB).

**Invalid input on purpose.** A fixed small share of values is out of range, of the wrong
type, or missing, and a few inputs name files that do not exist. How a program rejects bad
input is behavior that a conforming candidate has to reproduce.

**Novelty guidance instead of coverage guidance.** Without access to the program there is
no coverage signal, so the feedback is the reference's behavior fingerprint. An input that
reaches a fingerprint not seen before joins a corpus. The next parent is drawn from the
corpus with weight `(1 + finds) / sqrt((1 + class size) * (1 + picks))`: entries whose
mutants found new classes are preferred, entries of crowded classes and entries already
picked often are not. A picked entry gets an energy budget of mutants that doubles with
each find, up to 16. A quarter of the inputs are generated fresh from the grammar so that
the search does not stay near the seeds.

**Baseline.** The `random` strategy draws every input independently, half from the grammar
and half as a mutant of one of the original seeds, with no feedback. It uses the same
generator and mutators, so the comparison in the evaluation isolates the effect of the
feedback loop.

**Exploration never looks at the candidate.** A suite depends only on the reference, the
grammar, the seed and the budget. `compare` is `explore` followed by `replay`. This keeps
the score honest (inputs cannot be tuned toward or away from a candidate's weaknesses),
makes suites reusable across candidates, and makes scores of different candidates on the
same suite comparable.

**Determinism.** All randomness comes from one seeded generator. For a deterministic
reference the same seed and budget give the same suite, byte for byte, and a smaller budget
gives a prefix of the inputs of a larger one.

## Nondeterminism: measured, typed, reported

**Every input is run on the reference at least twice**, in differently named scratch
directories (the directory names also differ in length) and necessarily with different
process ids. If the two observations differ, a third run is added. This doubles the cost of
exploration; it is the price of only ever masking something that was seen to vary on that
input or on an input of the same class.

**Clock perturbation without a clock.** The tool cannot set the clock of an opaque program
portably. Instead, when the first run's output contains something that looks like a date,
time or epoch value, the second run of that input is postponed until 1.1 seconds have
passed (`--clock-wait`). Postponed runs of different inputs overlap, so the total added
time is at most one wait per exploration, not one per input. Limitation: a value that only
changes with the minute, hour or date does not change within a session and is not measured;
a suite replayed later would then report that line as a divergence. The remedy is to give
the program a fixed date through its own interface, or to re-explore.

**Typed line templates.** Where replicate outputs differ, the differing tokens must all be
of one type each: timestamp, path, address-like token, or number. The line becomes a
template in which the varying tokens are typed holes and everything else is literal. A
template is applied to both sides and blanks a line only if the whole line matches. Lines
that are equal as a multiset but differ in order yield an `unordered` mask for the stream.
Anything else (a word that changes, a line that appears in one run only, an exit status
that changes) is *unexplained*: the input is marked flaky, reported, and excluded from the
score. It is never masked.

**Scope of a mask.** A template that contains a literal word is shared by the inputs of
the behavior class in which it was learned. Within such a template a typed value that did
not vary (the count in `sorted 5 lines in <number> ms`) matches any value of its type but
is left in place and compared exactly; without this, an input with another count would not
be covered. A template with no literal word (a bare number on a line) is tied to the input
and line where it was measured.

**Chance agreement.** Two runs can print the same value by chance: a timing with three
decimals repeats in a few percent of pairs. Such an input ends up with no evidence of its
own. If its class has the template from another input, it is covered. If not, masks of
*other* classes are used as a hint, never as a mask: an input whose output contains a line
of a form that varies in another class is run up to three more times, and a mask is added
only if those runs show variation. A bare varying value that repeats in both runs of an
input, in a class with no other evidence, is not caught; the input then shows up as a
divergence that does not reproduce.

**The scratch path is the one substitution that is not learned.** The tool chose the
scratch path itself, so replacing its literal occurrences by `<SCRATCH>` uses exact
knowledge, not a guess. Each stream where it occurred is listed in the mask report.

**Every mask is reported** with its template, scope and the differing values that justify
it, in the text report and in the JSON report. `--no-mask` compares raw output; it exists
to measure what masking buys.

## Comparison

Status, stdout, stderr and file changes are compared separately, and each difference gets a
kind (`final-newline`, `line-order`, `whitespace`, `case`, `line-count`, `content`, ...).
The sorted set of `aspect:kind` pairs is the divergence *signature*. Signatures group
failing inputs into "the same kind of wrong".

stderr is compared exactly by default. Error messages are part of a command-line
interface, and scripts match on them. `--stderr presence` only compares whether anything
was written; `--stderr ignore` skips it.

## Minimization

Each failing input is shrunk with delta debugging over its structure: arguments, files,
lines of content, then characters of short content and of arguments. The predicate is "the
candidate still diverges from the reference *with the same signature*", so shrinking
cannot wander from one defect to a different one. Each predicate evaluation runs the
reference, the candidate, and the reference again, and re-learns masks from the two
reference runs, so a clock tick during minimization cannot fake a divergence.

The result is one-minimal: removing any single remaining unit makes the divergence
disappear. It is not guaranteed to be globally minimal (two lines that must stay equal
cannot be shortened one character at a time). Since an option and its value form a pair,
the argument pass additionally tries to remove every two adjacent arguments.

Up to two failing inputs per signature are minimized, smallest first; findings are then
deduplicated by reproducer and signature. Minimizing every failing input would spend most
of the run on re-finding the same reproducer.

## Scoring

**Class score.** The headline is the share of behavior classes on which the candidate
agreed with the reference on *every* input of the class. A class counts once however many
inputs fall into it, so the score does not move when near-duplicate inputs are added (this
is tested as a property). The per-input agreement rate is reported next to it because it is
what most people expect, but it rewards a candidate for the generator's habit of producing
many easy inputs.

**Partial credit** comes from the class structure: a candidate that fails only on, say,
unreadable files and on empty input loses two classes, not everything.

**Intervals.** Both proportions get a percentile bootstrap interval. For a proportion the
bootstrap distribution of the resampled count is binomial, so the percentiles are computed
exactly from the binomial distribution instead of by resampling; the result is the same as
an infinitely long resampling run and is deterministic. A known weakness of the percentile
bootstrap is that it collapses to a point when the observed proportion is 0 or 1. For a
perfect score the report therefore adds the zero-failure bound `1 - 0.05^(1/n)`: the
largest true disagreement rate that would still give n agreements out of n with
probability 5 %.

**Grader strength.** A perfect score from a weak suite means little, so every report says
how many classes were exercised and how many new classes each successive window of 100
inputs reached. A saturation curve that is still rising says the budget was too small.

## Things deliberately left out

- No built-in isolation of candidates (see above).
- No interactive programs: standard input is a file, there is no terminal.
- No comparison of timing, memory use or other resources.
- No inspection of the programs' code in any form.
