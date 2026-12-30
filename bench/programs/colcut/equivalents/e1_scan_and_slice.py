#!/usr/bin/env python3
"""colcut: print selected fields of delimited lines (equivalent implementation e1-scan-and-slice).

Written independently of reference.py against the same interface.  The field list is
compiled into merged intervals that are looked up by bisection; lines are read one at a
time in binary mode and fields are located by scanning for the delimiter and slicing,
without splitting the line into a list first.
"""

import bisect
import sys

HELP_TEXT = (
    "Usage: colcut -f LIST [OPTION]... [FILE]...\n"
    "Print selected fields of each line of the FILEs (standard input without FILE or for -).\n"
    "\n"
    "  -f, --fields=LIST            select these fields: N, N-M, N-, -M, separated by commas\n"
    "  -d, --delimiter=CHAR         field delimiter, one character (default: TAB)\n"
    "  -s, --only-delimited         do not print lines that contain no delimiter\n"
    "      --complement             select the fields that are not in LIST\n"
    "      --output-delimiter=STR   join the selected fields with STR\n"
    "  -h, --help                   show this help and exit\n"
)
DIGITS = frozenset("0123456789")


class UsageError(Exception):
    pass


class Settings:
    def __init__(self):
        self.fields = None
        self.delimiter = "\t"
        self.only_delimited = False
        self.complement = False
        self.output_delimiter = None
        self.files = []

    def assign(self, option, value):
        if option in ("-f", "--fields"):
            self.fields = value
        elif option in ("-d", "--delimiter"):
            self.delimiter = value
        else:
            self.output_delimiter = value


VALUE_OPTIONS = ("-f", "--fields", "-d", "--delimiter", "--output-delimiter")


def read_arguments(argv):
    settings = Settings()
    pending = list(argv)
    while pending:
        word = pending.pop(0)
        if word == "--":
            settings.files += pending
            break
        if word == "-h" or word == "--help":
            sys.stdout.write(HELP_TEXT)
            raise SystemExit(0)
        if word == "-s" or word == "--only-delimited":
            settings.only_delimited = True
            continue
        if word == "--complement":
            settings.complement = True
            continue
        if word in VALUE_OPTIONS:
            if not pending:
                raise UsageError("option " + word + " requires a value")
            settings.assign(word, pending.pop(0))
            continue
        if word.startswith("--"):
            head, equals, tail = word.partition("=")
            if equals and head in VALUE_OPTIONS:
                settings.assign(head, tail)
                continue
            raise UsageError("unknown option: " + word)
        if len(word) > 2 and (word.startswith("-f") or word.startswith("-d")):
            settings.assign(word[:2], word[2:])
            continue
        if word.startswith("-") and word != "-":
            raise UsageError("unknown option: " + word)
        settings.files.append(word)
    if settings.fields is None:
        raise UsageError("you must specify a list of fields")
    if len(settings.delimiter) != 1:
        raise UsageError("the delimiter must be a single character")
    return settings


def number(text):
    """The value of a run of at most nine ASCII digits, or None."""
    if not text or len(text) > 9 or not DIGITS.issuperset(text):
        return None
    return int(text)


class Selection:
    """Which field numbers a list selects: merged intervals, looked up by bisection."""

    def __init__(self, spec, complement):
        intervals = []
        for part in spec.split(","):
            bounds = self.bounds(part)
            if bounds is None:
                raise UsageError("invalid field list: " + spec)
            low, high = bounds
            intervals.append((low, float("inf") if high is None else high))
        intervals.sort()
        self.starts = []
        self.ends = []
        for low, high in intervals:
            if self.ends and low <= self.ends[-1] + 1:
                self.ends[-1] = max(self.ends[-1], high)
            else:
                self.starts.append(low)
                self.ends.append(high)
        self.complement = complement

    @staticmethod
    def bounds(part):
        if part.count("-") == 0:
            value = number(part)
            return None if value is None or value < 1 else (value, value)
        left, right = part.split("-", 1)
        if left == "" and right == "":
            return None
        low = 1 if left == "" else number(left)
        high = None if right == "" else number(right)
        if low is None or (right != "" and high is None):
            return None
        if low < 1 or (high is not None and high < low):
            return None
        return low, high

    def wants(self, position):
        index = bisect.bisect_right(self.starts, position) - 1
        inside = index >= 0 and position <= self.ends[index]
        return inside != self.complement


def cut(line, settings, selection):
    delimiter = settings.delimiter
    cursor = line.find(delimiter)
    if cursor < 0:
        return None if settings.only_delimited else line
    chosen = []
    start = 0
    position = 1
    while cursor >= 0:
        if selection.wants(position):
            chosen.append(line[start:cursor])
        start = cursor + 1
        position += 1
        cursor = line.find(delimiter, start)
    if selection.wants(position):
        chosen.append(line[start:])
    glue = delimiter if settings.output_delimiter is None else settings.output_delimiter
    return glue.join(chosen)


def process(stream, settings, selection, sink):
    for raw in stream:
        if raw.endswith(b"\n"):
            raw = raw[:-1]
        result = cut(raw.decode("utf-8", errors="surrogateescape"), settings, selection)
        if result is not None:
            sink.append(result.encode("utf-8", errors="surrogateescape") + b"\n")


def run(argv):
    settings = read_arguments(argv)
    selection = Selection(settings.fields, settings.complement)
    sink = []
    unreadable = False
    for name in settings.files if settings.files else ["-"]:
        if name == "-":
            process(sys.stdin.buffer, settings, selection, sink)
            continue
        try:
            stream = open(name, "rb")
        except OSError:
            sys.stderr.write("colcut: " + name + ": cannot read\n")
            unreadable = True
            continue
        try:
            with stream:
                content = stream.read()
        except OSError:
            sys.stderr.write("colcut: " + name + ": cannot read\n")
            unreadable = True
            continue
        process(iter_lines(content), settings, selection, sink)
    sys.stdout.buffer.write(b"".join(sink))
    return 1 if unreadable else 0


def iter_lines(content):
    """Lines of a byte string, split at newlines only, each with its newline."""
    start = 0
    while start < len(content):
        end = content.find(b"\n", start)
        if end < 0:
            yield content[start:]
            return
        yield content[start : end + 1]
        start = end + 1


if __name__ == "__main__":
    try:
        sys.exit(run(sys.argv[1:]))
    except UsageError as problem:
        sys.stderr.write("colcut: " + str(problem) + "\n")
        sys.exit(2)
