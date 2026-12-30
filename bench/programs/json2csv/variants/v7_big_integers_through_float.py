#!/usr/bin/env python3
"""json2csv: convert a JSON array of objects to CSV (variant v7-big-integers-through-float).

Usage: json2csv [-d CHAR] [--columns LIST] [--no-header] [--quote minimal|all] [FILE]

The input (FILE, or standard input without FILE or for "-") is one JSON document: an array
of objects, or a single object, which counts as an array of one.  Each object is a record.

Columns are the keys of all records in the order of their first appearance, or the names in
--columns LIST (comma-separated) in that order.  The first output line is the header unless
--no-header is given; with no columns at all nothing is printed.  A record that lacks a
column gives an empty field.

Values: a string is written as it is, true and false as those words, null as an empty
field, an integer in decimal, any other number the way Python's repr writes a float, and an
array or object as compact JSON text (", " and ": " separators, keys in input order,
non-ASCII characters kept).  Input bytes that are not valid UTF-8 are passed through; a
lone surrogate produced by an escape such as \\ud800 is written as U+FFFD.

A field is quoted when it contains the delimiter, a double quote, a carriage return or a
newline, or always with --quote all; a double quote inside is doubled.  Fields are joined
by the delimiter (default ","), and every line ends with a newline.

Exit status: 0; 1 when the input cannot be read, is not valid JSON or is not an array of
objects (nothing is printed then); 2 after a usage error.

Planted divergence: Integers of 10^15 and above are converted to floating point before
printing, so 12345678901234567890 comes out as 1.2345678901234567e+19. Threshold: only
integers with 16 or more digits.
"""

import json
import sys

USAGE = """\
Usage: json2csv [OPTION]... [FILE]
Convert a JSON array of objects to CSV.

  -d, --delimiter=CHAR    field delimiter, one character (default: ,)
      --columns=LIST      comma-separated column names, in output order
      --no-header         do not print the header line
      --quote=WHEN        minimal (default) or all
  -h, --help              show this help and exit
"""
VALUE_OPTIONS = {
    "-d": "delimiter",
    "--delimiter": "delimiter",
    "--columns": "columns",
    "--quote": "quote",
}


def usage_error(message):
    sys.stderr.write(f"json2csv: {message}\n")
    sys.exit(2)


def parse_args(argv):
    options = {"delimiter": ",", "columns": None, "header": True, "quote": "minimal"}
    files = []
    index = 0
    while index < len(argv):
        arg = argv[index]
        index += 1
        name, equals, value = arg.partition("=")
        if arg in ("-h", "--help"):
            sys.stdout.write(USAGE)
            sys.exit(0)
        if arg == "--no-header":
            options["header"] = False
        elif arg in VALUE_OPTIONS:
            if index >= len(argv):
                usage_error(f"option {arg} requires a value")
            options[VALUE_OPTIONS[arg]] = argv[index]
            index += 1
        elif equals and name.startswith("--") and name in VALUE_OPTIONS:
            options[VALUE_OPTIONS[name]] = value
        elif arg.startswith("-") and arg != "-":
            usage_error(f"unknown option: {arg}")
        else:
            files.append(arg)
    if len(options["delimiter"]) != 1:
        usage_error("the delimiter must be a single character")
    if options["quote"] not in ("minimal", "all"):
        usage_error(f"invalid --quote value: {options['quote']}")
    if len(files) > 1:
        usage_error("at most one FILE can be given")
    return options, files


def render(value):
    """The text of one JSON value as a CSV field."""
    if value is None:
        return ""
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        return str(value) if abs(value) < 10**15 else repr(float(value))
    if isinstance(value, float):
        return repr(value)
    return json.dumps(value, ensure_ascii=False)


def quote(field, options):
    special = options["delimiter"] in field or any(char in field for char in '"\r\n')
    if special or options["quote"] == "all":
        return '"' + field.replace('"', '""') + '"'
    return field


def encode(text):
    """UTF-8 bytes of the output.  Input bytes that were not valid UTF-8 come out unchanged;
    any other lone surrogate (from an escape such as \\ud800) is written as U+FFFD."""
    try:
        return text.encode("utf-8", errors="surrogateescape")
    except UnicodeEncodeError:
        cleaned = [
            "\ufffd" if "\ud800" <= char <= "\udfff" and not "\udc80" <= char <= "\udcff" else char
            for char in text
        ]
        return "".join(cleaned).encode("utf-8", errors="surrogateescape")


def main(argv):
    options, files = parse_args(argv)
    try:
        if files and files[0] != "-":
            with open(files[0], "rb") as handle:
                data = handle.read()
        else:
            data = sys.stdin.buffer.read()
    except OSError:
        sys.stderr.write(f"json2csv: {files[0]}: cannot read\n")
        return 1
    try:
        document = json.loads(data.decode("utf-8", errors="surrogateescape"))
    except (ValueError, RecursionError):
        sys.stderr.write("json2csv: invalid JSON\n")
        return 1
    records = [document] if isinstance(document, dict) else document
    if not isinstance(records, list):
        sys.stderr.write("json2csv: expected an array of objects\n")
        return 1
    for number, record in enumerate(records, start=1):
        if not isinstance(record, dict):
            sys.stderr.write(f"json2csv: record {number} is not an object\n")
            return 1
    if options["columns"] is not None:
        columns = options["columns"].split(",")
    else:
        columns = []
        seen = set()
        for record in records:
            for key in record:
                if key not in seen:
                    seen.add(key)
                    columns.append(key)
    lines = []
    if columns:
        if options["header"]:
            lines.append([quote(column, options) for column in columns])
        for record in records:
            lines.append([quote(render(record.get(column)), options) for column in columns])
    text = "".join(options["delimiter"].join(line) + "\n" for line in lines)
    sys.stdout.buffer.write(encode(text))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
