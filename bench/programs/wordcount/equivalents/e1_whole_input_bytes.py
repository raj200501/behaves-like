#!/usr/bin/env python3
"""wordcount built on whole-input byte operations.

Every input is read in one piece and measured with bytes methods (count, split) instead of
a character-by-character scan.  The command line is first flattened into a stream of events
by a generator and interpreted in a second step, and the total row is derived from the
finished per-file rows rather than accumulated along the way.
"""

import sys

NAME = "wordcount"

# One entry per count column, in output order: (short letter, long option, help text).
COUNTERS = (
    ("l", "lines", "print the number of lines"),
    ("w", "words", "print the number of words"),
    ("m", "chars", "print the number of characters"),
    ("c", "bytes", "print the number of bytes"),
    ("L", "max-line-length", "print the length of the longest line"),
)
LONGEST = 4  # the one column whose total is a maximum instead of a sum
UNSELECTED = (0, 1, 3)  # lines, words, bytes
BY_LETTER = {entry[0]: position for position, entry in enumerate(COUNTERS)}
BY_WORD = {entry[1]: position for position, entry in enumerate(COUNTERS)}
WHEN = ("auto", "always", "never")
HELP_COLUMN = 25

INTRO = """\
Usage: wordcount [OPTION]... [FILE]...
Print line, word, character and byte counts for each FILE, one row per FILE.
With no FILE, or when FILE is -, read standard input.

Options:"""

DETAILS = """\

Short options can be combined: -lw means -l -w.  Options and FILE arguments
can be mixed; every argument after -- is a FILE.  --total WHEN is accepted as
well as --total=WHEN, and the last --total wins.  Repeating another option
changes nothing.  Arguments are examined from left to right: the first -h or
--help prints this help, the first invalid argument is a usage error.

With none of -l, -w, -m, -c and -L the counts printed are lines, words and
bytes.  Counts are always printed in this order, whatever the order of the
options: lines, words, characters, bytes, longest line.

Counting rules:
  lines         newline characters
  words         runs of characters other than space, tab, newline, carriage
                return, form feed and vertical tab
  characters    the input is decoded as UTF-8; each byte that is not part of
                a valid sequence counts as one character
  bytes         bytes read
  longest line  the largest number of characters on one line, where lines are
                separated by newlines and the newline is not counted; text
                after the last newline is a line too

Rows: one per FILE in the order given (a FILE named twice is counted twice,
but standard input can be read only once: a second - counts as empty input),
then a row named "total" when WHEN is always, or when WHEN is auto (the
default) and more than one FILE was given.  The totals are sums, except for
the longest line, where the total is the maximum.

Layout: each number is right-aligned in a field as wide as the largest number
printed in any row; fields are separated by one space, and the FILE name
follows after one more space.  The row for standard input has no name when no
FILE was given.

Exit status: 0 if all went well, 1 if a FILE could not be read (a message is
written to standard error and the other FILEs are still processed), 2 after a
usage error."""


def help_text():
    """Assemble the help text; the option table is laid out from COUNTERS."""
    table = [(f"  -{letter}, --{word}", blurb) for letter, word, blurb in COUNTERS]
    table.append(("      --total=WHEN", "print a row of totals; WHEN is auto, always or never"))
    table.append(("  -h, --help", "show this help and exit"))
    option_lines = [spelling.ljust(HELP_COLUMN) + blurb for spelling, blurb in table]
    return "\n".join([INTRO, *option_lines, DETAILS]) + "\n"


def say(stream, message):
    stream.buffer.write(message.encode("utf-8", "surrogateescape"))
    stream.flush()


def events(argv):
    """Flatten the command line into (kind, payload) pairs, strictly left to right.

    Kinds: "file", "count" (payload: column index), "total" (payload: mode), "help" and
    "error" (payload: message).  Nothing is validated ahead of the consumer, so whichever
    of "help" and "error" comes first on the command line is also seen first.
    """
    rest = iter(argv)
    for word in rest:
        if word == "--":
            for name in rest:
                yield "file", name
        elif word[:2] == "--":
            option, assigned, value = word[2:].partition("=")
            if option == "total":
                if not assigned:
                    value = next(rest, None)
                if value is None:
                    yield "error", "option --total requires a value"
                elif value in WHEN:
                    yield "total", value
                else:
                    expected = "expected auto, always or never"
                    yield "error", f"invalid value for --total: '{value}' ({expected})"
            elif option != "help" and option not in BY_WORD:
                yield "error", f"unknown option: --{option}"
            elif assigned:
                yield "error", f"option --{option} does not take a value"
            elif option == "help":
                yield "help", None
            else:
                yield "count", BY_WORD[option]
        elif word[:1] == "-" and len(word) > 1:
            for letter in word[1:]:
                if letter == "h":
                    yield "help", None
                elif letter in BY_LETTER:
                    yield "count", BY_LETTER[letter]
                else:
                    yield "error", f"unknown option: -{letter}"
        else:
            yield "file", word


def measure(data):
    """Return (lines, words, characters, bytes, longest line) for one input held in memory."""
    pieces = data.split(b"\n")
    newlines = len(pieces) - 1
    lengths = [len(piece.decode("utf-8", "surrogateescape")) for piece in pieces]
    # bytes.split() without arguments splits at exactly the six ASCII whitespace bytes, and
    # those never occur inside a multi-byte sequence, so this equals the count on the text.
    return (newlines, len(data.split()), sum(lengths) + newlines, len(data), max(lengths))


def slurp(name):
    if name is None or name == "-":
        return sys.stdin.buffer.read()
    with open(name, "rb") as source:
        return source.read()


def totals(table):
    """Combine the per-input counts column by column."""
    if not table:
        return (0,) * len(COUNTERS)
    columns = zip(*(counts for counts, _label in table), strict=True)
    return tuple(
        max(column) if position == LONGEST else sum(column)
        for position, column in enumerate(columns)
    )


def run(argv):
    chosen = set()
    when = "auto"
    files = []
    for kind, payload in events(argv):
        if kind == "file":
            files.append(payload)
        elif kind == "count":
            chosen.add(payload)
        elif kind == "total":
            when = payload
        elif kind == "help":
            say(sys.stdout, help_text())
            return 0
        else:
            say(sys.stderr, f"{NAME}: {payload}\nTry '{NAME} --help' for more information.\n")
            return 2

    table = []
    failed = False
    for name in files or (None,):
        try:
            data = slurp(name)
        except OSError as problem:
            shown = "-" if name is None else name
            say(sys.stderr, f"{NAME}: {shown}: {problem.strerror}\n")
            failed = True
        else:
            table.append((measure(data), name))
    if when == "always" or (when == "auto" and len(files) > 1):
        table.append((totals(table), "total"))

    shown_columns = sorted(chosen) or UNSELECTED
    grid = [[counts[position] for position in shown_columns] for counts, _label in table]
    width = len(str(max((number for row in grid for number in row), default=0)))
    output = []
    for (_counts, label), row in zip(table, grid, strict=True):
        cells = " ".join(f"{number:{width}d}" for number in row)
        output.append(cells if label is None else f"{cells} {label}")
        output.append("\n")
    say(sys.stdout, "".join(output))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(run(sys.argv[1:]))
