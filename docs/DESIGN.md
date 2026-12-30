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

**Input files stay inside `work`, and a name that cannot be a file is left out.** The name
of an input file is a relative path. A name that is absolute or contains `..` is never
created, whether it comes from a mutation or from a suite file written by someone else: a
replayed suite must not be able to write outside the run root. A name the file system
refuses (`.`, a name that ends in `/`, one longer than a file name may be, one that lies
below another input file) is left out in the same way, and the program runs without that
file. The alternative, rejecting the whole input, would make one mutated name abort an
exploration; a program that is told to read a file that is not there has behavior worth
comparing.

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

**Output is compared up to the output limit.** Two programs that both exceed the limit and
agree on the part before it are reported as agreeing; a difference further on is not seen.
Raise `--max-output` when the programs legitimately print more than the default 1 MiB.

**Bytes are kept as bytes.** Output is stored and compared byte for byte whether or not it
is valid UTF-8; suites and reports hold such data in base64. Reports and class names are
always printable text: a byte that is not part of valid UTF-8 is shown as `\xNN`, and in a
class fingerprint as `?`.

**A reproducer in the text report can be read back without ambiguity.** Content is shown
between double quotes with backslash and double quote escaped, newline, tab and carriage
return as `\n`, `\t` and `\r`, and every character that a reader or a terminal would not
show as a visible character (control characters, invalid UTF-8, no-break and zero-width
spaces, line separators) as the `\xNN` of its bytes. An earlier revision left the backslash
alone, so the two characters backslash and `n` looked like a newline, and it passed
characters such as U+009B through to the terminal. `tests/test_properties.py` reads
generated content back from its rendering. The JSON report holds the exact bytes in any
case.

## Behavior classes

The reference is opaque, so the tool needs its own notion of "a kind of behavior". A
behavior class is the set of inputs whose reference observation has the same *fingerprint*:
the status, the wording of the first line of stderr, a coarse shape of stdout (how many
lines relative to the input, whether it ends in a newline, field structure, character
classes) and the kinds of file changes. The fingerprint is built only from the reference's
observable behavior, so classes exist before any candidate is looked at.

**A fingerprint contains no value that can change between runs.** It is computed after the
scratch path has been replaced by `<SCRATCH>`, and in the stderr line every value is
replaced by a placeholder for its kind: timestamp, path, address-like token, number, a word
that contains digits, quoted text, and any word that also occurs in the input (a file name
or an offending token echoed back). The stdout features do not depend on line order. Without
this, an input whose message contains a temporary file name or a line number would found a
class of its own on every run: the number of classes would grow with the budget, the suite
would not be reproducible, and masks, which are shared within a class, would never reach a
second input. (An earlier revision had exactly this defect; `tests/test_fingerprint.py`
holds the cases.)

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

**Two spec keys exist because generation was too weak without them.** `required = true`
on a flag makes the generator pass it in 95 % of the inputs; a utility that does nothing
without `-f LIST` otherwise spends most of the budget on the same usage error. `[tokens]
lines` lists whole example lines; about 70 % of generated lines are one of them unchanged.
A date formatter or a calculator rejects nearly every line assembled from independent
tokens, so without example lines its normal paths were hardly reached. Both keys only
change how often something is generated; invalid inputs remain part of every suite.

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
reaches a fingerprint not seen before joins a corpus. The `novelty` strategy has two
sources of inputs, a fresh draw from the grammar and a mutant of a corpus entry, and
divides its inputs between them according to what each has yielded recently: over the last
40 inputs of each source it takes the share that reached a new class (smoothed by one
success and one failure), raises both to the third power and splits in that proportion,
never giving a source less than 10 %. Equal yields split evenly; a source with twice the
yield gets eight ninths.

A mutation parent is drawn from the corpus with weight
`(1 + finds) / sqrt((1 + class size) * (1 + picks))`: entries whose mutants found new
classes are preferred, entries of crowded classes and entries already picked often are
not. A picked entry gets an energy budget of mutants that doubles with each find, up to 16.

*Why the share is adaptive.* The first version mutated corpus entries for nearly all of
its inputs: a fixed quarter of the parent picks went to the grammar, and every other pick
spent its whole energy on mutants. On most of the fixture programs a fresh grammar draw
reached a new class clearly more often than a mutant did, and that version exercised fewer
classes and found fewer planted divergences than the feedback-free baseline. Which source
pays off depends on the program and on how far the exploration has come, so the split is
now measured instead of fixed. The cost is that early inputs are spent learning the yields.

*What the feedback buys* is reported in the README's evaluation, and it is less than the
design hoped for. In the committed benchmark the `novelty` strategy reaches more behavior
classes than the baseline from a hundred inputs on, and it does not detect more of the
planted divergences: the detection rates of the two strategies differ by less than the
runs of one strategy differ from each other. The grammar and the mutators, which both
strategies share, do most of the work. The feedback stays the default because the score
is computed over classes and more classes per input make it a statement about more of the
program's behavior; `--strategy random` selects the baseline, and the benchmark keeps
measuring both.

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
gives a prefix of the inputs of a larger one. A run that is limited by time (`--time`)
gives a prefix whose length depends on the speed of the machine; the suite and the report
record the time limit, and the input budget as null, so that such a suite is recognizable.
(The command line used to pass a budget of one million inputs along with a time limit, and
that number appeared in the report as if it had been asked for.) The limit ends generation
only after the first input has run: a suite without inputs cannot be graded, so a machine
too slow for the limit gets a small suite and not an empty one.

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

**A hole is no wider than the measured values justify.** A timestamp hole keeps the layout
of the values that were seen (separators, digit groups, letter groups); a number hole
accepts only integers when every measured value was an integer; an address hole requires
the `0x` prefix when every measured value had it. The first version used one general
pattern per type, and a candidate that printed the time in another format
(`2026-12-30 10:13` for `2026-12-30T10:13:08Z`) passed, because both are timestamps. A
mask exists to hide a value that changes, not a format that differs.

**Scope of a mask.** A template that contains a literal word is shared by the inputs of
the behavior class in which it was learned. Within such a template a typed value that did
not vary (the count in `sorted 5 lines in <number> ms`) matches any value of its type but
is left in place and compared exactly; without this, an input with another count would not
be covered. A template with no literal word (a bare number on a line) is tied to the input
and line where it was measured.

**Chance agreement.** Two runs can print the same value by chance: a timing with three
decimals repeats in a few percent of pairs, and two lines that come out in varying order
agree half the time. Such an input ends up with no evidence of its own. If its class has
the mask from another input, it is covered. If not, there are two further steps, and both
only ever gather evidence; neither applies a mask that was not measured.

1. *During exploration*, masks of other classes are used as a hint. An input whose output
   contains a line of a form that varies in another class is run up to three more times.
   When line order was seen to vary in another class, an input with few lines is run until
   agreement is unlikely to be chance: if its lines came out in a uniformly random order,
   all runs would agree with probability at most 1 %. That is 8 runs for two different
   lines, 4 for three, 3 for four, and the usual 2 from five lines on. The template
   fixture, whose listing mode prints names in varying order, is the case this rule was
   made for: a listing of two names agreed in both runs half the time, and an equivalent
   implementation that lists names in another order was then reported as divergent. The
   extra runs are counted in a note of every suite ("N input(s) were run again on the
   reference (M run(s))").
2. *During grading*, when the reference is at hand (`compare`, or `replay --reference`), an
   input on which the candidate differs from the stored behavior *only* in typed values or
   line order is run on the reference again, three times or as often as rule 1 asks for.
   Variation is recorded as in exploration and the comparison repeated. After two inputs of
   a class showed no variation the class is left alone, which bounds the cost for a
   candidate that really prints wrong values. A difference in wording, line count or status
   never triggers these runs: no mask could remove it.

The same happens with variation that no mask type explains, and there it costs more,
because the input that agreed by chance stays in the score with one of its outputs as the
expected one. A reference that prints one of eight words at random agrees with itself on
one input in eight. Such variation has no form that could be looked for in other outputs,
so the rule is by class: when an input is flagged as flaky, every other input of its class
is run three more times, and those that vary are flagged too. A test of this project
showed the need: it expected at least three of four such inputs to be flagged and failed
in continuous integration when only one was. With the extra runs, an input with eight
equally likely outputs escapes with probability 8^-4, about 1 in 4000, instead of 1 in 8.

What remains: `replay` without `--reference` cannot confirm anything and reports such an
input as a divergence; a value that changes only rarely (a date at midnight) can be missed
by all runs; and the 1 % bound assumes independent, uniformly ordered output, which a
program that orders by memory address or scheduling need not follow.

One more case is not chance at all. On a quiet machine a short duration, printed with
three decimals, can be the same in every run of the reference, and an equivalent
implementation that needs a few microseconds more prints another value every time. No
number of further reference runs produces evidence, the class has no mask if none of its
other inputs varied, and the difference is reported. It happened in continuous integration
to the check of the line-sort fixture, whose suite of example inputs is small; the check
now leaves out differences confined to output that the fixture's manifest declares
run-dependent. The tool itself is unchanged: reporting a value that was never seen to vary
is the stated rule, and the alternative, guessing that a number is a duration, is what
measured masking exists to avoid.

**The scratch path is the one substitution that is not learned.** The tool chose the
scratch path itself, so replacing its literal occurrences by `<SCRATCH>` uses exact
knowledge, not a guess. Each stream where it occurred is listed in the mask report.

**Every mask is reported** with its template, scope and the differing values that justify
it, in the text report and in the JSON report. `--no-mask` compares raw output; it exists
to measure what masking buys.

**No scored input means no verdict.** Flaky inputs are listed in the report and left out
of the score. If that leaves nothing, the reference is not a usable oracle for these inputs
and the tool says so: the result is `NOT GRADED`, `agrees` is false and the exit status is
2. Reporting agreement on zero inputs, which an earlier revision did, would turn a broken
reference into a perfect score.

**A reference that cannot be started is an error; a candidate that cannot be started
fails.** A run of a command that does not exist is recorded as status `exit:127` with a
message from the tool. For a candidate that is a result: it fails every input, which is
what a grader should say about a program that was not delivered. For the reference it
would make the tool's own message the expected behavior, and a candidate with the same
typo would agree with it, so `compare`, `explore`, `minimize` and `replay --reference`
stop with exit status 2 before anything is run.

**Exit status 1 is reserved for "the candidate diverges".** A grader is driven by scripts
that read the exit status, so a defect of the tool must never look like a verdict. An
exception that the command line does not expect is printed with its traceback and ends
with status 2; an earlier revision left it to the interpreter, whose status for an
uncaught exception is 1. Suite files are checked when they are loaded (required keys,
types, every input's class defined, run limits and environment usable, every mask pattern
a regular expression), so a truncated or hand-edited suite is reported as such, with the
file name, instead of failing somewhere in the middle of a replay. A test damages a real
suite in one place at a time and requires that it is either rejected on loading or can be
graded.

**The candidate is run once per input.** Its nondeterminism is not measured; a candidate
whose output varies where the reference's does not is simply wrong on the runs where it
differs. Such divergences often fail to reproduce when minimization runs both programs
again. They still count against the score, but no reproducer is listed; the report states
how many there were (`not_reproduced`).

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

**Normalization.** Removal alone leaves accidents of the original input in the reproducer:
one failing input shrinks to a file `in2.txt` containing `3`, another to `in1.txt`
containing `m`, and the report lists one defect twice. At the fixpoint the reproducer is
therefore normalized, each step only if the divergence stays: an input file that an
argument names is renamed to `a`, `b`, ... (with its extension if the divergence needs
it), and every letter and digit of standard input, of the file contents and of the
operands becomes `a`, or `0` for a digit that cannot become a letter. In content of at
most 32 characters, punctuation and other characters that are not white space are replaced
too, one at a time, so that a file containing `!` and one containing `?` end up the same.
Another round of removal passes follows, so one-minimality holds for the final form.
Arguments that start with `-` are not touched: another letter there is another option.

**An argument may shrink to the empty string.** An earlier revision kept at least one
character of every argument. Comparing the installed `printf` implementations showed the
cost: "a second argument is ignored with a warning in one implementation and silently in
the other" was reported twice, once with the reproducer `["", "2"]` and once with
`["d", "0"]`. The empty string is a legal argument and the smaller statement, so both
now shrink to `["", ""]`.

Up to two failing inputs per signature are minimized, smallest first; findings are then
deduplicated by reproducer and signature, which after normalization merges inputs that
fail for the same reason. Minimizing every failing input would spend most of the run on
re-finding the same reproducer.

Two entries with the same signature are not merged when their reproducers differ, even
when they look like one defect, for example an option reached once as `-u` and once as
`--upper`. That the reference treats two spellings alike on one input does not show that
it does so on all inputs, and a candidate can be wrong for one spelling only, so a merge
would be a guess. The report keeps both entries and says why they stay separate.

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
- No masking of a program's own name. Masks come from variation between runs of the
  reference, and its name does not vary there, so a candidate under another file name that
  prints its name differs from the reference in that place. Learning both names from the
  two commands is on the roadmap in the README; until then the limitation is stated there.
- No inspection of the programs' code in any form.
