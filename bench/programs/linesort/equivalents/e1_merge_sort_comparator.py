#!/usr/bin/env python3
"""linesort: sort lines of text (equivalent implementation e1-merge-sort-comparator).

Written independently of reference.py against the same interface: the command line is
declared the same way, but the ordering is produced by a hand-written merge sort driven by
an explicit three-way comparison instead of the built-in sort on (key, line) pairs.
"""

import argparse
import re
import sys
import time

LEADING_NUMBER = re.compile(r"[ \t]*(-?\d+(?:\.\d+)?)")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="linesort",
        description="Sort the lines of each FILE (standard input when none is given).",
    )
    parser.add_argument("-r", "--reverse", action="store_true", help="reverse the comparisons")
    parser.add_argument(
        "-n", "--numeric", action="store_true", help="compare by the number at the start of the key"
    )
    parser.add_argument("-f", "--fold-case", action="store_true", help="ignore case in keys")
    parser.add_argument(
        "-u", "--unique", action="store_true", help="keep one line for each distinct key"
    )
    parser.add_argument("-k", "--key", type=int, metavar="N", help="compare by field N (from 1)")
    parser.add_argument(
        "-t", "--separator", metavar="CHAR", help="field separator for -k (default: blanks)"
    )
    parser.add_argument(
        "-s", "--stable", action="store_true", help="keep the input order of equal keys"
    )
    parser.add_argument("-o", "--output", metavar="FILE", help="write the result to FILE")
    parser.add_argument(
        "--stats", action="store_true", help="report the line count and the time taken"
    )
    parser.add_argument("files", nargs="*", metavar="FILE", help="files to sort")
    return parser


class Record:
    """One input line with its comparison key."""

    __slots__ = ("key", "line")

    def __init__(self, line, options):
        self.line = line
        self.key = self.extract(line, options)

    @staticmethod
    def extract(line, options):
        selected = line
        if options.key is not None:
            if options.separator:
                pieces = line.split(options.separator)
            else:
                pieces = line.split()
            selected = pieces[options.key - 1] if len(pieces) >= options.key else ""
        if options.fold_case:
            selected = selected.lower()
        if not options.numeric:
            return selected
        found = LEADING_NUMBER.match(selected)
        if found is None:
            return 0.0
        return float(found.group(1))


def three_way(left, right):
    if left < right:
        return -1
    if left > right:
        return 1
    return 0


def make_order(options):
    """A comparison of two records: negative when the first one goes first."""
    sign = -1 if options.reverse else 1

    def order(first, second):
        outcome = three_way(first.key, second.key)
        if outcome == 0 and not options.stable:
            outcome = three_way(first.line, second.line)
        return sign * outcome

    return order


def merge_sort(records, order):
    """A stable merge sort: of two records that compare equal the earlier one stays first."""
    if len(records) <= 1:
        return list(records)
    middle = len(records) // 2
    left = merge_sort(records[:middle], order)
    right = merge_sort(records[middle:], order)
    merged = []
    i = j = 0
    while i < len(left) and j < len(right):
        if order(right[j], left[i]) < 0:
            merged.append(right[j])
            j += 1
        else:
            merged.append(left[i])
            i += 1
    merged.extend(left[i:])
    merged.extend(right[j:])
    return merged


def drop_repeated_keys(records):
    result = []
    for record in records:
        if result and result[-1].key == record.key:
            continue
        result.append(record)
    return result


def load(names):
    """Lines of all inputs, and the number of inputs that could not be read."""
    failures = 0
    collected = []
    if not names:
        blobs = [sys.stdin.buffer.read()]
    else:
        blobs = []
        for name in names:
            try:
                with open(name, "rb") as stream:
                    blobs.append(stream.read())
            except OSError:
                sys.stderr.write("linesort: cannot read " + name + "\n")
                failures += 1
    for blob in blobs:
        if not blob:
            continue
        text = blob.decode("utf-8", errors="surrogateescape")
        pieces = text.split("\n")
        if pieces[-1] == "":
            pieces.pop()
        collected.extend(pieces)
    return collected, failures


def main(argv):
    parser = build_parser()
    options = parser.parse_args(argv)
    if options.key is not None and options.key < 1:
        parser.error("-k: field number must be at least 1")
    if options.separator is not None and len(options.separator) != 1:
        parser.error("-t: separator must be a single character")
    clock = time.perf_counter()
    lines, failures = load(options.files)
    records = merge_sort([Record(line, options) for line in lines], make_order(options))
    if options.unique:
        records = drop_repeated_keys(records)
    output = "".join(record.line + "\n" for record in records)
    encoded = output.encode("utf-8", errors="surrogateescape")
    if options.output is None:
        sys.stdout.buffer.write(encoded)
    else:
        try:
            with open(options.output, "wb") as sink:
                sink.write(encoded)
        except OSError:
            sys.stderr.write("linesort: cannot write " + options.output + "\n")
            failures += 1
    if options.stats:
        spent = (time.perf_counter() - clock) * 1000.0
        sys.stderr.write("linesort: sorted %d lines in %.3f ms\n" % (len(lines), spent))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.setrecursionlimit(10000)
    sys.exit(main(sys.argv[1:]))
