# Spec files

A spec file tells behaves-like what a command accepts, so that generated test inputs
exercise the interface instead of being rejected as usage errors. It is optional: without
one, the interface is taken from the reference command's `--help` output and from seed
inputs. Use a spec when the help text is missing, incomplete, or cannot express what you
know (value ranges, the format of an input file, the separator characters worth trying).

A spec never states what the correct output is. Expected behavior always comes from running
the reference.

Pass the file with `--spec FILE`. The format is TOML; a file whose name ends in `.json` is
read as JSON with the same structure. Unknown keys are errors, so that a typo is noticed
rather than ignored.

## Complete example

```toml
version = 1          # required; this document describes version 1
help = true          # also read the reference's --help output (default: true)

[stdin]
format = "lines"     # what standard input looks like (see "Content formats")

[[flag]]
names = ["-r", "--reverse"]            # a switch: no "value" key

[[flag]]
names = ["-k", "--key"]
value = "int"                          # the option takes a value of this kind
min = 1
max = 4

[[flag]]
names = ["-t", "--separator"]
value = "char"
chars = ",:;| "                        # characters worth trying

[[flag]]
names = ["--total"]
value = "choice"
choices = ["auto", "always", "never"]

[[flag]]
names = ["-o", "--output"]
value = "file"
role = "output"                        # a name to write to; the file is not created

[[positional]]
name = "FILE"
value = "file"                         # an input file, created in the scratch directory
format = "lines"                       # with content of this format
min = 0                                # how many times the operand may appear
max = 3

[tokens]
words = ["apple", "Apple", "10", "9", "-3", "1.5"]   # vocabulary for generated content
lines = ["apple 10", "Apple 9"]                      # whole lines for line-oriented content

[env]
LINESORT_COLUMNS = "80"                # extra environment variables for every run

[[example]]                            # a seed input written inline
args = ["-n", "-r"]
stdin = "10\n9\n100\n-3\n"

[[example]]
args = ["-u", "names.txt"]
files = { "names.txt" = "bob\nAlice\nalice\n" }
```

## Reference

### Top level

| key | type | default | meaning |
|---|---|---|---|
| `version` | integer | required | must be `1` |
| `help` | boolean | `true` | whether to run the reference with `--help` (then `-h`) and merge what its help text declares |
| `[stdin]` | table | `format = "lines"` | format of standard input |
| `[[flag]]` | array of tables | none | options |
| `[[positional]]` | array of tables | none | operands, in command-line order |
| `[tokens]` | table | none | `words`: list of strings used as vocabulary in generated content and string values. `lines`: list of whole example lines (no line breaks); when given, about 70 % of the lines generated for `lines` and `text` content are one of them, unchanged, and the rest are composed from the vocabulary as usual. Use it when a line has a syntax of its own: a date, an expression, a template. |
| `[env]` | table | none | environment variables (string values) added to the fixed environment of every run |
| `[[example]]` | array of tables | none | seed inputs |

### `[stdin]`

| key | type | default | meaning |
|---|---|---|---|
| `format` | string | `"lines"` | one of the content formats below; `"none"` means the command does not read standard input |
| `delimiter` | string | tab for `delimited`, `,` otherwise | field delimiter for `delimited` and `csv` |

### `[[flag]]`

| key | type | meaning |
|---|---|---|
| `names` | list of strings | every spelling of the option (`-k`, `--key`); required |
| `value` | string | value kind (below); omit for a switch |
| `required` | boolean | the command needs this option to do its job; generated inputs then almost always include it (default: false) |
| `min`, `max` | number | bounds of an `int` or `float` value |
| `choices` | list of strings | the allowed values of a `choice` |
| `chars` | string | candidate characters for a `char` |
| `examples` | list of strings | sample values for a `string`, used as they are and as a base for variation |
| `role` | `"input"` or `"output"` | for `file` values: create an input file, or only invent a name to write to |
| `format`, `delimiter` | string | content format of a generated input file |

### `[[positional]]`

Same value keys as a flag (`value` defaults to `"string"`), plus:

| key | type | default | meaning |
|---|---|---|---|
| `name` | string | `ARG<n>` | label used in notes |
| `min`, `max` | integer | `0`, `1` | how many times the operand may appear |
| `value_min`, `value_max` | number | none | bounds of an `int` or `float` operand |

### Value kinds

| kind | generated values |
|---|---|
| `int`, `float` | mostly small values inside the bounds, the bounds themselves, and a few invalid ones (out of range, not a number, empty) |
| `string` | the examples and vocabulary, some of them altered, occasionally empty |
| `char` | one of `chars`; occasionally two characters or none |
| `choice` | one of `choices`; occasionally something that is not a choice |
| `file` | `role = "input"`: a new file in the scratch directory with content of `format`, occasionally a name that does not exist. `role = "output"`: an unused file name |

Invalid values are generated on purpose: the way a command rejects bad input is part of its
behavior, and the candidate has to match it.

### Content formats

| format | content |
|---|---|
| `none` | nothing |
| `text` | prose-like lines of words |
| `lines` | one record per line: words, numbers, mixed case, duplicates |
| `delimited` | fields separated by `delimiter` |
| `csv` | comma-separated values with quoting, often with a header row |
| `json` | JSON documents: objects, arrays, arrays of records, scalars |
| `kv` | `key=value` lines |

All formats include the empty input, input without a final newline, blank lines, non-ASCII
text, and a small share of large inputs. Mutation is structure-aware: it edits lines,
fields, columns, JSON tree nodes or keys and values, depending on the format.

### `[[example]]` and seed directories

An example is one input: `args` (list of strings), `stdin` (string) and `files` (table of
file name to content). All three are optional. Content that is not valid UTF-8 can be given
as `{ base64 = "..." }`.

`--seeds DIR` adds a directory of seed inputs. A file named `*.case.json` holds a whole
input as a JSON object with the same three keys; any other regular file is taken as the
standard input of an input without arguments. Seeds are run first, in file-name order, and
are the starting points for mutation.

## How the sources are combined

1. Flags and positionals of the spec are used as written.
2. Flags found in the help text are added. When a help flag shares a spelling with a spec
   flag, the spec entry stays and only gains the extra spellings.
3. Positionals come from the spec if it has any, otherwise from the usage line of the help
   text.
4. Options that occur only in seed arguments are added as switches (or as string options
   when written `--name=value`).
5. The standard input format comes from `[stdin]`; without that table it is inferred from
   the seeds (`json`, `csv`, `delimited`, `kv` or `lines`). Input files that help-derived
   file arguments point to get the format inferred from seed files.
6. Vocabulary is the spec's `words` plus tokens harvested from the seeds.

`behaves-like explore` prints one `grammar:` line per source so that you can see what was
understood, and the grammar is stored in the suite file.

## Writing a spec in practice

Start without one and look at the `grammar:` lines. Add a spec when:

- an option's value is typed too loosely (the help says `-k N` but only 1 to 4 make sense
  for your data): give `min` and `max`;
- a file operand needs a particular format: set `format`;
- the command has no usable `--help`: list the flags, and set `help = false` if running
  `--help` has side effects;
- you know inputs that matter (a boundary case from a bug report): add `[[example]]`
  entries or a seed directory.

Keep the declared ranges honest rather than wide. The generator probes just outside them on
its own.
