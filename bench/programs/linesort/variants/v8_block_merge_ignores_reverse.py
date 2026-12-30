#!/usr/bin/env python3
"""linesort: sort lines of text (variant v8-block-merge-ignores-reverse).

Lines come from the FILE arguments, or from standard input when there are none.  Every
input is split at newlines; a last line without a newline still counts as a line.  The
result is written with one newline after every line.

Comparison: the key of a line is the whole line, or field N with -k N (fields are separated
by runs of blanks, or by the -t character; a missing field is the empty string).  With -f the
key is lower-cased.  With -n the key is the number at its start (optional minus sign, digits,
optional fraction; leading blanks skipped) and 0 when there is none.  Lines with equal keys
are ordered by comparing the whole lines, unless -s is given, in which case they keep their
input order.  -r reverses the result of every comparison, including that last one.  -u keeps
only the first line of each run of equal keys in the sorted order.

Exit status: 0 on success, 1 when a FILE could not be read or the output could not be
written (the readable inputs are still sorted), 2 after a usage error.

Planted divergence: Inputs of more than 512 lines are sorted in blocks of 512 lines that are
then merged; the merge always assumes ascending blocks, so with -r (and without -s) the
result is out of order. Threshold: only inputs with more than 512 lines.
"""

import argparse
import heapq
import re
import sys
import time

NUMBER = re.compile(r"[ \t]*(-?\d+(?:\.\d+)?)")
BLOCK = 512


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


def read_lines(paths):
    """All input lines in order, and whether every input could be read."""
    ok = True
    lines = []
    sources = paths or [None]
    for path in sources:
        if path is None:
            data = sys.stdin.buffer.read()
        else:
            try:
                with open(path, "rb") as handle:
                    data = handle.read()
            except OSError:
                sys.stderr.write(f"linesort: cannot read {path}\n")
                ok = False
                continue
        text = data.decode("utf-8", errors="surrogateescape")
        if text.endswith("\n"):
            text = text[:-1]
        elif not text:
            continue
        lines.extend(text.split("\n"))
    return lines, ok


def key_of(line, options):
    """The comparison key of a line under the given options."""
    if options.key is None:
        key = line
    else:
        fields = line.split(options.separator) if options.separator else line.split()
        key = fields[options.key - 1] if options.key <= len(fields) else ""
    if options.fold_case:
        key = key.lower()
    if options.numeric:
        match = NUMBER.match(key)
        return float(match.group(1)) if match else 0.0
    return key


def sort_lines(lines, options):
    keyed = [(key_of(line, options), line) for line in lines]
    if options.stable:
        keyed.sort(key=lambda pair: pair[0], reverse=options.reverse)
    elif len(keyed) <= BLOCK:
        keyed.sort(reverse=options.reverse)
    else:
        blocks = [
            sorted(keyed[start : start + BLOCK], reverse=options.reverse)
            for start in range(0, len(keyed), BLOCK)
        ]
        keyed = list(heapq.merge(*blocks))
    if options.unique:
        kept = []
        for pair in keyed:
            if not kept or kept[-1][0] != pair[0]:
                kept.append(pair)
        keyed = kept
    return [line for _, line in keyed]


def main(argv):
    parser = build_parser()
    options = parser.parse_args(argv)
    if options.key is not None and options.key < 1:
        parser.error("-k: field number must be at least 1")
    if options.separator is not None and len(options.separator) != 1:
        parser.error("-t: separator must be a single character")
    started = time.perf_counter()
    lines, ok = read_lines(options.files)
    result = sort_lines(lines, options)
    payload = "".join(line + "\n" for line in result).encode("utf-8", errors="surrogateescape")
    if options.output is None:
        sys.stdout.buffer.write(payload)
    else:
        try:
            with open(options.output, "wb") as handle:
                handle.write(payload)
        except OSError:
            sys.stderr.write(f"linesort: cannot write {options.output}\n")
            ok = False
    if options.stats:
        elapsed = (time.perf_counter() - started) * 1000.0
        sys.stderr.write(f"linesort: sorted {len(lines)} lines in {elapsed:.3f} ms\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
