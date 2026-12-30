#!/usr/bin/env python3
"""wordcount: print line, word, character and byte counts for files or standard input.

Reference implementation.  Each input is read in fixed-size blocks and fed through a small
state machine, so memory use does not grow with the input.  Nothing is printed until every
input has been counted, because the column width depends on the largest number in the report.
"""

import codecs
import sys

PROG = "wordcount"
BLOCK_SIZE = 4096
WHITESPACE = " \t\r\f\v"  # the newline is handled separately by the state machine
COLUMNS = ("lines", "words", "chars", "bytes", "longest")
DEFAULT_COLUMNS = ("lines", "words", "bytes")
SHORT_OPTIONS = {"l": "lines", "w": "words", "m": "chars", "c": "bytes", "L": "longest"}
LONG_OPTIONS = {
    "--lines": "lines",
    "--words": "words",
    "--chars": "chars",
    "--bytes": "bytes",
    "--max-line-length": "longest",
}
TOTAL_MODES = ("auto", "always", "never")

HELP = """\
Usage: wordcount [OPTION]... [FILE]...
Print line, word, character and byte counts for each FILE, one row per FILE.
With no FILE, or when FILE is -, read standard input.

Options:
  -l, --lines            print the number of lines
  -w, --words            print the number of words
  -m, --chars            print the number of characters
  -c, --bytes            print the number of bytes
  -L, --max-line-length  print the length of the longest line
      --total=WHEN       print a row of totals; WHEN is auto, always or never
  -h, --help             show this help and exit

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
usage error.
"""


class UsageError(Exception):
    """The command line cannot be interpreted."""


def emit(stream, text):
    """Write text to a standard stream as UTF-8, passing undecodable bytes through unchanged."""
    stream.buffer.write(text.encode("utf-8", errors="surrogateescape"))
    stream.flush()


def select(selected, column):
    """Add a column to the selection; selecting it again changes nothing."""
    if column not in selected:
        selected.append(column)


def parse_args(argv):
    """Return (columns, total_mode, operands), or None when the help text was requested."""
    selected = []
    total_mode = "auto"
    operands = []
    index = 0
    while index < len(argv):
        arg = argv[index]
        index += 1
        if arg == "--":
            operands.extend(argv[index:])
            break
        if arg.startswith("--"):
            name, equals, value = arg.partition("=")
            if name == "--total":
                if not equals:
                    if index == len(argv):
                        raise UsageError("option --total requires a value")
                    value = argv[index]
                    index += 1
                if value not in TOTAL_MODES:
                    raise UsageError(
                        f"invalid value for --total: '{value}' (expected auto, always or never)"
                    )
                total_mode = value
            elif name == "--help" or name in LONG_OPTIONS:
                if equals:
                    raise UsageError(f"option {name} does not take a value")
                if name == "--help":
                    return None
                select(selected, LONG_OPTIONS[name])
            else:
                raise UsageError(f"unknown option: {name}")
        elif arg.startswith("-") and arg != "-":
            for letter in arg[1:]:
                if letter == "h":
                    return None
                if letter not in SHORT_OPTIONS:
                    raise UsageError(f"unknown option: -{letter}")
                select(selected, SHORT_OPTIONS[letter])
        else:
            operands.append(arg)
    if not selected:
        selected = list(DEFAULT_COLUMNS)
    columns = [column for column in COLUMNS if column in selected]
    return columns, total_mode, operands


def decoded_blocks(stream):
    """Yield (text, byte_count) per block; a character split between two blocks stays whole."""
    decoder = codecs.getincrementaldecoder("utf-8")(errors="surrogateescape")
    while True:
        block = stream.read(BLOCK_SIZE)
        yield decoder.decode(block, final=not block), len(block)
        if not block:
            break


def count_stream(stream):
    """Count one input and return its counts keyed by column name."""
    lines = words = chars = size = longest = 0
    line_length = 0
    in_word = False
    for text, byte_count in decoded_blocks(stream):
        size += byte_count
        chars += len(text)
        for char in text:
            if char == "\n":
                lines += 1
                if line_length > longest:
                    longest = line_length
                line_length = 0
                in_word = False
            else:
                line_length += 1
                if char in WHITESPACE:
                    in_word = False
                elif not in_word:
                    in_word = True
                    words += 1
    if line_length > longest:
        longest = line_length
    return {"lines": lines, "words": words, "chars": chars, "bytes": size, "longest": longest}


def count_operand(operand):
    """Count standard input (operand None or "-") or the named file."""
    if operand is None or operand == "-":
        return count_stream(sys.stdin.buffer)
    with open(operand, "rb") as handle:
        return count_stream(handle)


def add_counts(total, counts):
    """Fold the counts of one input into the running totals."""
    for column in COLUMNS:
        if column == "longest":
            total[column] = max(total[column], counts[column])
        else:
            total[column] += counts[column]


def number_width(rows, columns):
    """Return the number of digits of the largest number that the given rows will show."""
    largest = 0
    for counts, _name in rows:
        for column in columns:
            if counts[column] > largest:
                largest = counts[column]
    return len(str(largest))


def format_row(counts, name, columns, width):
    """Return one output row without its newline."""
    fields = [str(counts[column]).rjust(width) for column in columns]
    if name is not None:
        fields.append(name)
    return " ".join(fields)


def main(argv):
    try:
        parsed = parse_args(argv)
    except UsageError as error:
        emit(sys.stderr, f"{PROG}: {error}\nTry '{PROG} --help' for more information.\n")
        return 2
    if parsed is None:
        emit(sys.stdout, HELP)
        return 0
    columns, total_mode, operands = parsed
    status = 0
    rows = []
    total = dict.fromkeys(COLUMNS, 0)
    for operand in operands or [None]:
        try:
            counts = count_operand(operand)
        except OSError as error:
            label = "-" if operand is None else operand
            emit(sys.stderr, f"{PROG}: {label}: {error.strerror}\n")
            status = 1
            continue
        rows.append((counts, operand))
        add_counts(total, counts)
    report = list(rows)
    if total_mode == "always" or (total_mode == "auto" and len(operands) > 1):
        report.append((total, "total"))
    width = number_width(report, columns)
    lines = [format_row(counts, name, columns, width) for counts, name in report]
    emit(sys.stdout, "".join(line + "\n" for line in lines))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
