#!/usr/bin/env python3
"""linesort: sort lines of text (equivalent implementation e2-streamed-groupby).

Written independently of reference.py against the same interface.  Inputs are read line by
line in binary mode and each line is decoded on its own; descending order is obtained by
sorting ascending and reversing; duplicates are removed with itertools.groupby.
"""

import argparse
import itertools
import operator
import re
import sys
import time

NUMBER_AT_START = re.compile(r"[ \t]*(-?\d+(?:\.\d+)?)")


def arguments(argv):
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
    options = parser.parse_args(argv)
    if options.key is not None and options.key < 1:
        parser.error("-k: field number must be at least 1")
    if options.separator is not None and len(options.separator) != 1:
        parser.error("-t: separator must be a single character")
    return options


def lines_of(stream):
    """Decoded lines of a binary stream, without their newlines."""
    for raw in stream:
        if raw.endswith(b"\n"):
            raw = raw[:-1]
        yield raw.decode("utf-8", errors="surrogateescape")


def gather(paths):
    lines = []
    all_read = True
    if not paths:
        lines.extend(lines_of(sys.stdin.buffer))
        return lines, all_read
    for path in paths:
        try:
            stream = open(path, "rb")
        except OSError:
            sys.stderr.write(f"linesort: cannot read {path}\n")
            all_read = False
            continue
        with stream:
            try:
                lines.extend(lines_of(stream))
            except OSError:
                sys.stderr.write(f"linesort: cannot read {path}\n")
                all_read = False
    return lines, all_read


def key_function(options):
    def field(line):
        if options.key is None:
            return line
        parts = line.split(options.separator) if options.separator else line.split()
        try:
            return parts[options.key - 1]
        except IndexError:
            return ""

    def text_key(line):
        chosen = field(line)
        return chosen.lower() if options.fold_case else chosen

    def number_key(line):
        match = NUMBER_AT_START.match(text_key(line))
        return float(match.group(1)) if match else 0.0

    return number_key if options.numeric else text_key


def arrange(lines, options):
    """Pairs (key, line) in output order."""
    key = key_function(options)
    pairs = [(key(line), line) for line in lines]
    first = operator.itemgetter(0)
    if options.stable:
        if options.reverse:
            # Descending keys with ties in input order: sort the reversed input ascending
            # (ties then stay in reversed input order) and reverse the whole result.
            pairs.reverse()
            pairs.sort(key=first)
            pairs.reverse()
        else:
            pairs.sort(key=first)
    else:
        pairs.sort()
        if options.reverse:
            pairs.reverse()
    if options.unique:
        pairs = [next(group) for _, group in itertools.groupby(pairs, key=first)]
    return pairs


def main(argv):
    options = arguments(argv)
    begin = time.perf_counter()
    lines, all_read = gather(options.files)
    pairs = arrange(lines, options)
    chunks = [line.encode("utf-8", errors="surrogateescape") + b"\n" for _, line in pairs]
    status = 0 if all_read else 1
    if options.output is None:
        sys.stdout.buffer.write(b"".join(chunks))
    else:
        try:
            with open(options.output, "wb") as target:
                target.writelines(chunks)
        except OSError:
            sys.stderr.write(f"linesort: cannot write {options.output}\n")
            status = 1
    if options.stats:
        milliseconds = (time.perf_counter() - begin) * 1000.0
        sys.stderr.write(f"linesort: sorted {len(lines)} lines in {milliseconds:.3f} ms\n")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
