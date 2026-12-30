# JSON formats

behaves-like writes three JSON documents: the report (`--format json`, `report.json`), the
suite (`behaves-like explore`, `suite.json`, `regression.suite.json`) and the benchmark
results (`behaves-like bench`, `results.json`). Each carries a `schema` string. The number
at its end is the format version; it changes only when a consumer of the previous version
would misread the new one. Adding a key is not a version change, so consumers must ignore
keys they do not know.

Current versions: `behaves-like/report/1`, `behaves-like/suite/1`, `behaves-like/bench/1`.

## Common objects

### Bytes

Output and input content is bytes. In JSON it is a string when the bytes are valid UTF-8,
and otherwise an object `{"base64": "..."}`.

### Input (`input`, `reproducer`)

```json
{"args": ["-n", "-r"], "stdin": "10\n9\n", "files": {"in.txt": "b\na\n"}}
```

| key | type | meaning |
|---|---|---|
| `args` | list of strings | command-line arguments after the command |
| `stdin` | bytes | standard input; omitted when empty |
| `files` | object: name to bytes | files created in the working directory before the run; omitted when there are none. Names are relative paths; a name that is absolute, contains `..` or cannot be created is left out of the run |

### Observation (`expected`, `actual`)

| key | type | meaning |
|---|---|---|
| `status` | string | `exit:N`, `signal:NAME`, `timeout`, or `output-limit` |
| `exit_code` | integer or null | null when the process did not exit on its own |
| `signal` | integer | present when a signal ended the process |
| `timed_out` | boolean | present and true when the time limit was hit |
| `stdout`, `stderr` | bytes | captured output, cut at the output limit |
| `stdout_truncated`, `stderr_truncated` | boolean | present and true when the stream hit the limit |
| `files` | list | changes in the working directory, sorted by path (below) |
| `root` | string | `"<SCRATCH>"`: the run's scratch path has been replaced by this token in every stream |
| `escapes` | list of strings | present when the run left files in its private home or temporary directory |

A file change is `{"path": "out.txt", "change": "created", "state": {...}}` with `change`
one of `created`, `modified`, `deleted`. `state` is absent for `deleted`; otherwise it is
`{"kind": "file", "mode": "0644", "content": <bytes>}` where `kind` is `file`, `dir`,
`symlink` (content is the link target) or `other`, `mode` is the permission bits as a
string of octal digits, `content` is present for files and symbolic links, and
`truncated: true` appears when the content was cut at the file size limit.

### Mask

| key | type | meaning |
|---|---|---|
| `kind` | string | `timestamp`, `path`, `address`, `number`, `unordered`, or several hole kinds joined by `+` |
| `stream` | string | `stdout`, `stderr` or `file:<path>` |
| `shape` | string | the line template: `<type>` is a masked value, `{type}` is any value of that type that is compared as is |
| `pattern` | string | regular expression (Python syntax) that a whole line must match for the mask to apply; named groups are the masked spans |
| `line` | integer | present when the template has no literal word: zero-based line the mask is tied to |
| `evidence` | list of strings | values that were seen to differ between reference runs |
| `scope` | string | report only: id of the class or input the mask applies to |

A mask of kind `path` without a `pattern` records that the scratch directory path occurred
in that stream and was replaced by `<SCRATCH>`. A mask of kind `unordered` means the lines
of that stream are compared as a multiset.

## Report: `behaves-like/report/1`

| key | type | meaning |
|---|---|---|
| `schema` | string | `behaves-like/report/1` |
| `tool_version` | string | version of behaves-like that wrote the report |
| `reference`, `candidate` | string | the two commands |
| `agrees` | boolean | true when the candidate agreed on every behavior class; the process exit status is 0 exactly then |
| `graded` | boolean | false when no input could be scored: there were no inputs, or the reference disagreed with itself on every one. There is no verdict then: `agrees` is false and the exit status is 2 |
| `config` | object | `seed`, `budget` (null when only a time limit ended the generation), `time_limit` (seconds; present only when one was set), `strategy`, `clock_wait`, `run` (limits and extra environment), `stderr` (comparison mode), `masking` |
| `score` | object | see below |
| `strength` | object | how much the suite exercised: `inputs`, `scored_inputs`, `classes`, and `saturation` = `{"window": 100, "new_classes": [...]}`, the number of classes first reached in each successive window of 100 inputs |
| `classes` | list | one entry per behavior class: `id`, `fingerprint`, `inputs`, `agree`, `masks` |
| `masks` | list | every mask in use, each with its `scope` |
| `flaky` | list | inputs on which the reference disagreed with itself in a way no mask explains: `id`, `input`, `reasons`. They are not scored |
| `findings` | list | distinct divergences, most frequent signature first (below) |
| `not_reproduced` | integer | diverging inputs for which no finding is listed because the candidate agreed when both programs were run again during minimization; they still count against the score. A number above zero suggests that the candidate's own output varies between runs |
| `notes` | list of strings | remarks about the exploration (clock perturbation, repeated runs, early stop) |
| `runs` | object | number of program runs: `reference` and `candidate` in total; of these, `confirmation` (reference runs made during grading to confirm value-only divergences) and `minimization` (reference and candidate runs spent on shrinking) |
| `elapsed_seconds` | number | wall-clock time of the whole operation |

### `score`

```json
{
  "confidence": 0.95,
  "classes": {"agree": 67, "total": 68, "score": 0.985294,
              "low": 0.955882, "high": 1.0},
  "cases":   {"agree": 147, "total": 150, "score": 0.98,
              "low": 0.953333, "high": 1.0}
}
```

`classes` is the headline: the share of behavior classes on which the candidate agreed with
the reference on every input of the class. `cases` is the share of inputs. `low` and `high`
are the bounds of the percentile bootstrap interval at `confidence`. When the score is
perfect the bootstrap interval has width zero, so a `zero_failure_bound` object is added:
the largest disagreement rate (for classes and for cases) that would still produce no
failure in a sample of this size with probability `1 - confidence`. When no input was
scored, `total` is 0 and `score`, `low` and `high` are null.

### Finding

| key | type | meaning |
|---|---|---|
| `signature` | string | sorted `aspect:kind` pairs joined by `;`, for example `status:exit:0->exit:1;stderr:missing` |
| `inputs_with_signature` | integer | scored inputs whose divergence has this signature |
| `classes` | list of strings | ids of the classes those inputs belong to |
| `source_case` | string | id of the suite input the reproducer was shrunk from |
| `reproducer` | input | the minimized input |
| `original_size`, `size` | integer | size before and after shrinking: number of arguments and files plus the bytes of all arguments, file names and content |
| `one_minimal` | boolean | true when removing any single remaining unit makes the divergence disappear; false when the test budget ran out or no reference was available |
| `minimize_tests` | integer | predicate evaluations spent |
| `differences` | list | `{"aspect", "kind", "detail"}` with `aspect` one of `status`, `stdout`, `stderr`, `files` |
| `expected`, `actual` | observation | what the reference and the candidate did on the reproducer |

Difference kinds for text (`stdout`, `stderr`): `missing`, `unexpected`, `final-newline`,
`line-order`, `whitespace`, `case`, `line-count`, `content`. For `status` the kind is
`<expected>-><actual>`. For `files` the kind is `not-created`, `not-modified` or
`not-deleted` (the candidate did not make the change), `unexpectedly-created`,
`unexpectedly-modified` or `unexpectedly-deleted` (it made a change the reference did not),
`change`, `type`, `mode`, or `content-` followed by one of the text kinds.

## Suite: `behaves-like/suite/1`

A suite holds everything needed to grade a candidate without the reference and without the
generator.

| key | type | meaning |
|---|---|---|
| `schema` | string | `behaves-like/suite/1` |
| `reference` | string | the command the suite was built from |
| `config` | object | `seed`, `budget` (null when only a time limit ended the generation), `time_limit` (seconds; present only when one was set, and such a suite depends on the speed of the machine), `strategy`, `clock_wait`, `run` |
| `grammar` | object | the interface as understood: `flags`, `positionals`, `stdin`, `words`, `lines`, `env`, `seeds` (a count), `notes` |
| `classes` | list | `id`, `fingerprint`, `masks` (masks shared by the inputs of the class) |
| `cases` | list | inputs in the order they were run (below) |
| `notes` | list of strings | remarks about the exploration |
| `reference_runs` | integer | reference runs spent building the suite |

### Case

| key | type | meaning |
|---|---|---|
| `id` | string | `c0001`, ... (`r0001`, ... in a regression suite) |
| `class` | string | id of the behavior class |
| `origin` | string | `seed`, `generated`, `mutated` or `minimized` |
| `input` | input | the test input |
| `expected` | observation | what the reference did |
| `masks` | list | masks that apply to this input only; omitted when empty |
| `flaky` | list of strings | reasons the input is excluded from scoring; omitted when empty |

### Fingerprint

A fingerprint names a behavior class. It has four parts separated by ` | `: the status, the
first line of stderr with every value replaced by a letter for its kind (`0` number, `Q`
quoted text, `T` timestamp, `P` path, `X` address-like token, `#` word with digits, `@`
word that occurs in the input), the shape of stdout (line count bucket and its relation to
the number of input records, final newline, field count, character classes), and the kinds
of file changes. Two inputs are in the same class when the reference's observable behavior
on them has the same fingerprint. A fingerprint is printable text; a character that is not
printable appears as `?`.

## JUnit output

`--format junit` writes one `<testcase>` per behavior class, named by class id and
fingerprint, inside one `<testsuite name="behaves-like">`. A class with at least one
diverging input has a `<failure>` element listing up to five of its inputs. The properties
`reference`, `candidate`, `class_score` and `case_score` are attached to the suite. When no
input could be scored, one more test case named `verdict` carries an `<error>` element.

## Benchmark results: `behaves-like/bench/1`

`behaves-like bench` writes `results.json` (`smoke.json` with `--smoke`) and the tables
rendered from it as `results.md`.

| key | type | meaning |
|---|---|---|
| `schema` | string | `behaves-like/bench/1` |
| `config` | object | `budget`, `runs`, `jobs`, `smoke`, and `budgets`, the grid of budgets at which detection is reported |
| `environment` | object | `date`, `platform`, `cpus`, `cpu_model`, `memory_gib`, `python`, `version` |
| `summary` | object | the aggregated figures behind the tables: `detection`, `detection_by_subtlety`, `detection_by_category`, `detection_per_run`, `classes`, `saturation`, `variants`, `programs`, `false_alarms`, `interval_width`, `reproducers`, `time` |
| `programs` | list | one entry per fixture program (below) |
| `elapsed_seconds` | number | wall-clock time of the whole benchmark |

A program entry has `name`, `candidates` (`divergent` and `equivalent` counts),
`nondeterminism` (what the fixture's manifest declares), `grammar` (notes on what was
understood of the interface), `runs`, `reproducers` and `minimization` (`seconds`, `runs`).

A run is one suite and the grading of every candidate against it: `strategy`, `seed`,
`inputs`, `flaky_inputs`, `classes` (classes exercised by the first `b` inputs, per budget
`b`), `saturation`, `masks` (kinds learned), `reference_runs`, `confirmation_runs`,
`explore_seconds`, `replay_seconds` and `candidates`. A candidate record has `id`, `truth`
(`divergent` or `equivalent`), `category`, `subtlety`, `first_failure` (1-based position of
the first diverging input, or null), `failing_inputs` (as `compare` grades),
`failing_inputs_unconfirmed` (learned masks only, no confirmation runs),
`failing_inputs_unmasked` (raw comparison), `confirmation_runs`, and `budgets`: per budget
the class score, the input score and the widths of their intervals.

A reproducer record has `candidate`, `signature`, `original_size`, `size`, `tests`,
`one_minimal` and the `reproducer` input.
