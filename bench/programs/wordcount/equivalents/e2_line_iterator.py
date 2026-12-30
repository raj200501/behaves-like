#!/usr/bin/env python3
"""wordcount organised around a line iterator and a few small classes.

Inputs are walked line by line (binary line iteration); each line is decoded on its own
and its words are found by mapping every separator to a space and splitting.  Options are
resolved through a single table of spellings, the selected columns are kept as a bit mask,
and the totals live in the same Tally class that counts a single input.
"""

import sys

PROGRAM = "wordcount"

LINES, WORDS, CHARS, BYTES, LONGEST = 1, 2, 4, 8, 16
FIELDS = (
    (LINES, "lines"),
    (WORDS, "words"),
    (CHARS, "chars"),
    (BYTES, "size"),
    (LONGEST, "longest"),
)
SPELLINGS = {
    "-l": LINES,
    "--lines": LINES,
    "-w": WORDS,
    "--words": WORDS,
    "-m": CHARS,
    "--chars": CHARS,
    "-c": BYTES,
    "--bytes": BYTES,
    "-L": LONGEST,
    "--max-line-length": LONGEST,
}
HELP_SPELLINGS = ("-h", "--help")
TOTAL_CHOICES = frozenset(("auto", "always", "never"))
SEPARATORS_TO_SPACE = str.maketrans("\t\r\f\v", "    ")

HELP_PARAGRAPHS = (
    (
        "Usage: wordcount [OPTION]... [FILE]...",
        "Print line, word, character and byte counts for each FILE, one row per FILE.",
        "With no FILE, or when FILE is -, read standard input.",
    ),
    (
        "Options:",
        "  -l, --lines            print the number of lines",
        "  -w, --words            print the number of words",
        "  -m, --chars            print the number of characters",
        "  -c, --bytes            print the number of bytes",
        "  -L, --max-line-length  print the length of the longest line",
        "      --total=WHEN       print a row of totals; WHEN is auto, always or never",
        "  -h, --help             show this help and exit",
    ),
    (
        "Short options can be combined: -lw means -l -w.  Options and FILE arguments",
        "can be mixed; every argument after -- is a FILE.  --total WHEN is accepted as",
        "well as --total=WHEN, and the last --total wins.  Repeating another option",
        "changes nothing.  Arguments are examined from left to right: the first -h or",
        "--help prints this help, the first invalid argument is a usage error.",
    ),
    (
        "With none of -l, -w, -m, -c and -L the counts printed are lines, words and",
        "bytes.  Counts are always printed in this order, whatever the order of the",
        "options: lines, words, characters, bytes, longest line.",
    ),
    (
        "Counting rules:",
        "  lines         newline characters",
        "  words         runs of characters other than space, tab, newline, carriage",
        "                return, form feed and vertical tab",
        "  characters    the input is decoded as UTF-8; each byte that is not part of",
        "                a valid sequence counts as one character",
        "  bytes         bytes read",
        "  longest line  the largest number of characters on one line, where lines are",
        "                separated by newlines and the newline is not counted; text",
        "                after the last newline is a line too",
    ),
    (
        "Rows: one per FILE in the order given (a FILE named twice is counted twice,",
        "but standard input can be read only once: a second - counts as empty input),",
        'then a row named "total" when WHEN is always, or when WHEN is auto (the',
        "default) and more than one FILE was given.  The totals are sums, except for",
        "the longest line, where the total is the maximum.",
    ),
    (
        "Layout: each number is right-aligned in a field as wide as the largest number",
        "printed in any row; fields are separated by one space, and the FILE name",
        "follows after one more space.  The row for standard input has no name when no",
        "FILE was given.",
    ),
    (
        "Exit status: 0 if all went well, 1 if a FILE could not be read (a message is",
        "written to standard error and the other FILEs are still processed), 2 after a",
        "usage error.",
    ),
)


class BadUsage(Exception):
    pass


class CommandLine:
    """The parsed command line: column mask, total mode, FILE list and the help request."""

    def __init__(self, argv):
        self.mask = 0
        self.total = "auto"
        self.files = []
        self.wants_help = False
        self._todo = argv[::-1]  # a stack with the next argument on top
        while self._todo and not self.wants_help:
            self._take(self._todo.pop())

    def _take(self, word):
        if word == "--":
            self.files.extend(reversed(self._todo))
            self._todo.clear()
        elif word.startswith("--"):
            self._long(word)
        elif word.startswith("-") and word != "-":
            self._cluster(word)
        else:
            self.files.append(word)

    def _long(self, word):
        cut = word.find("=")
        spelling = word if cut < 0 else word[:cut]
        if spelling == "--total":
            if cut >= 0:
                choice = word[cut + 1 :]
            elif self._todo:
                choice = self._todo.pop()
            else:
                raise BadUsage("option --total requires a value")
            if choice not in TOTAL_CHOICES:
                raise BadUsage(
                    f"invalid value for --total: '{choice}' (expected auto, always or never)"
                )
            self.total = choice
            return
        if spelling not in SPELLINGS and spelling not in HELP_SPELLINGS:
            raise BadUsage(f"unknown option: {spelling}")
        if cut >= 0:
            raise BadUsage(f"option {spelling} does not take a value")
        self._switch(spelling)

    def _cluster(self, word):
        for letter in word[1:]:
            spelling = "-" + letter
            if spelling not in SPELLINGS and spelling not in HELP_SPELLINGS:
                raise BadUsage(f"unknown option: {spelling}")
            self._switch(spelling)
            if self.wants_help:
                return

    def _switch(self, spelling):
        if spelling in HELP_SPELLINGS:
            self.wants_help = True
        else:
            self.mask |= SPELLINGS[spelling]


class Tally:
    """Counts for one input, or the running totals over several inputs."""

    __slots__ = ("chars", "lines", "longest", "size", "words")

    def __init__(self):
        self.lines = self.words = self.chars = self.size = self.longest = 0

    def read(self, source):
        """Count every line of a binary stream; a line ends at a newline byte or at the end."""
        for raw in source:
            text = raw.decode("utf-8", errors="surrogateescape")
            self.size += len(raw)
            self.chars += len(text)
            if text.endswith("\n"):
                self.lines += 1
                text = text[:-1]
            if len(text) > self.longest:
                self.longest = len(text)
            runs = text.translate(SEPARATORS_TO_SPACE).split(" ")
            self.words += len(runs) - runs.count("")
        return self

    def absorb(self, other):
        self.lines += other.lines
        self.words += other.words
        self.chars += other.chars
        self.size += other.size
        self.longest = max(self.longest, other.longest)

    def numbers(self, mask):
        """The selected counts as decimal strings, in output order."""
        return [str(getattr(self, attribute)) for bit, attribute in FIELDS if mask & bit]


def tally_of(name):
    if name in (None, "-"):
        return Tally().read(sys.stdin.buffer)
    with open(name, "rb") as source:
        return Tally().read(source)


def put(stream, text):
    stream.buffer.write(text.encode("utf-8", errors="surrogateescape"))
    stream.flush()


def main():
    try:
        command = CommandLine(sys.argv[1:])
    except BadUsage as complaint:
        put(sys.stderr, f"{PROGRAM}: {complaint}\n")
        put(sys.stderr, f"Try '{PROGRAM} --help' for more information.\n")
        return 2
    if command.wants_help:
        put(sys.stdout, "\n\n".join("\n".join(lines) for lines in HELP_PARAGRAPHS) + "\n")
        return 0

    mask = command.mask or LINES | WORDS | BYTES
    grand = Tally()
    exit_status = 0
    printed = []  # (number strings, name or None)
    for name in command.files or [None]:
        try:
            tally = tally_of(name)
        except OSError as failure:
            put(sys.stderr, f"{PROGRAM}: {'-' if name is None else name}: {failure.strerror}\n")
            exit_status = 1
        else:
            grand.absorb(tally)
            printed.append((tally.numbers(mask), name))
    many = len(command.files) > 1
    if command.total == "always" or (many and command.total == "auto"):
        printed.append((grand.numbers(mask), "total"))

    width = max((len(number) for numbers, _name in printed for number in numbers), default=0)
    for numbers, name in printed:
        row = " ".join(f"{number:>{width}}" for number in numbers)
        if name is not None:
            row += " " + name
        put(sys.stdout, row + "\n")
    return exit_status


if __name__ == "__main__":
    sys.exit(main())
