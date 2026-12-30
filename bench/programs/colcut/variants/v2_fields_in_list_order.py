#!/usr/bin/env python3
"""colcut: print selected fields of delimited lines (variant v2-fields-in-list-order).

Usage: colcut -f LIST [-d CHAR] [-s] [--complement] [--output-delimiter STR] [FILE]...

LIST is a comma-separated list of field numbers and ranges, counted from 1: N, N-M, N-
(field N to the last one) and -M (the first M fields); numbers have at most 9 digits.
Selected fields are printed in the order they have on the line, each one once, whatever the
order of LIST.  With --complement the fields that are NOT in LIST are printed.

Lines are separated by newlines; a last line without a newline is a line too, and every
output line ends with a newline.  A line that does not contain the delimiter is printed
unchanged, or dropped with -s.  The delimiter is a TAB unless -d gives another single
character; fields are joined by the input delimiter unless --output-delimiter is given.

Input comes from the FILEs in order, or from standard input when there is none ("-" also
means standard input).  Exit status: 0, 1 when a FILE could not be read (the others are
still processed), 2 after a usage error.

Planted divergence: Without --complement the fields are printed in the order of LIST instead
of their order on the line, and a field listed twice is printed twice; visible only when
LIST is not ascending or repeats a field.
"""

import sys

USAGE = """\
Usage: colcut -f LIST [OPTION]... [FILE]...
Print selected fields of each line of the FILEs (standard input without FILE or for -).

  -f, --fields=LIST            select these fields: N, N-M, N-, -M, separated by commas
  -d, --delimiter=CHAR         field delimiter, one character (default: TAB)
  -s, --only-delimited         do not print lines that contain no delimiter
      --complement             select the fields that are not in LIST
      --output-delimiter=STR   join the selected fields with STR
  -h, --help                   show this help and exit
"""


def fail(message):
    sys.stderr.write(f"colcut: {message}\n")
    sys.exit(2)


def is_number(text):
    return text != "" and len(text) <= 9 and all(char in "0123456789" for char in text)


def parse_list(text):
    """Ranges (first, last) of a field list; last is None for an open range."""
    ranges = []
    for item in text.split(","):
        first, dash, last = item.partition("-")
        if not dash:
            if not is_number(first) or int(first) < 1:
                fail(f"invalid field list: {text}")
            ranges.append((int(first), int(first)))
            continue
        if (first and not is_number(first)) or (last and not is_number(last)):
            fail(f"invalid field list: {text}")
        if not first and not last:
            fail(f"invalid field list: {text}")
        low = int(first) if first else 1
        high = int(last) if last else None
        if low < 1 or (high is not None and high < low):
            fail(f"invalid field list: {text}")
        ranges.append((low, high))
    return ranges


def parse_args(argv):
    options = {"fields": None, "delimiter": "\t", "only": False, "complement": False, "out": None}
    files = []
    names = {
        "-f": "fields",
        "--fields": "fields",
        "-d": "delimiter",
        "--delimiter": "delimiter",
        "--output-delimiter": "out",
    }
    index = 0
    while index < len(argv):
        arg = argv[index]
        index += 1
        if arg == "--":
            files.extend(argv[index:])
            break
        if arg in ("-h", "--help"):
            sys.stdout.write(USAGE)
            sys.exit(0)
        if arg in ("-s", "--only-delimited"):
            options["only"] = True
        elif arg == "--complement":
            options["complement"] = True
        elif arg in names:
            if index >= len(argv):
                fail(f"option {arg} requires a value")
            options[names[arg]] = argv[index]
            index += 1
        elif arg.startswith("--") and arg.split("=", 1)[0] in names and "=" in arg:
            name, value = arg.split("=", 1)
            options[names[name]] = value
        elif arg[:2] in ("-f", "-d") and len(arg) > 2:
            options[names[arg[:2]]] = arg[2:]
        elif arg.startswith("-") and arg != "-":
            fail(f"unknown option: {arg}")
        else:
            files.append(arg)
    if options["fields"] is None:
        fail("you must specify a list of fields")
    if len(options["delimiter"]) != 1:
        fail("the delimiter must be a single character")
    options["ranges"] = parse_list(options["fields"])
    return options, files


def selected(number, ranges):
    return any(low <= number and (high is None or number <= high) for low, high in ranges)


def cut_line(line, options):
    """The output for one line, or None when the line is dropped."""
    delimiter = options["delimiter"]
    if delimiter not in line:
        return None if options["only"] else line
    fields = line.split(delimiter)
    if options["complement"]:
        keep = [
            field
            for number, field in enumerate(fields, start=1)
            if not selected(number, options["ranges"])
        ]
    else:
        keep = []
        for low, high in options["ranges"]:
            last = len(fields) if high is None else min(high, len(fields))
            keep.extend(fields[low - 1 : last])
    joiner = delimiter if options["out"] is None else options["out"]
    return joiner.join(keep)


def main(argv):
    options, files = parse_args(argv)
    status = 0
    output = []
    for name in files or ["-"]:
        if name == "-":
            data = sys.stdin.buffer.read()
        else:
            try:
                with open(name, "rb") as handle:
                    data = handle.read()
            except OSError:
                sys.stderr.write(f"colcut: {name}: cannot read\n")
                status = 1
                continue
        text = data.decode("utf-8", errors="surrogateescape")
        lines = text.split("\n")
        if lines[-1] == "":
            lines.pop()
        for line in lines:
            result = cut_line(line, options)
            if result is not None:
                output.append(result + "\n")
    sys.stdout.buffer.write("".join(output).encode("utf-8", errors="surrogateescape"))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
